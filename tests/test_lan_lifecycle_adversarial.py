"""Adversarial personal LAN lifecycle tests with synthetic data; no listeners."""
import base64
import json
import threading
import unittest
import uuid
from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from courtmon import personal_lan as L
from courtmon import personal_lan_crypto as P
from courtmon import personal_lan_crypto as wifi

NOW = 1_800_000_000


class FakeHttp:
    """No socket, but exercises actual server start/stop and key rotation."""
    def __init__(self, _address, _handler, _owner, _context):
        self.server_port = 8799
    def serve_forever(self, **_kwargs):
        return
    def close_clients(self):
        return
    def shutdown(self):
        return
    def server_close(self):
        return


class LanLifecycleAdversarialTests(unittest.TestCase):
    def setUp(self):
        self.now = NOW
        self.binding = "synthetic-account"
        self.paid = NOW + 3600
        self.until = NOW + 120
        self.reads = 0
        self.guard_calls = 0
        self.active_guard = 0

        @contextmanager
        def guard():
            self.guard_calls += 1
            self.active_guard += 1
            try:
                yield self.binding, self.paid, self.until
            finally:
                self.active_guard -= 1

        def snapshot(node, upload):
            self.reads += 1
            self.assertEqual(self.active_guard, 1)
            return {"generated": self.now, "cases": [{
                "number": "Synthetic-1", "court_name": "Учебный суд", "instance": "First",
                "next_hearing": "2027-01-01", "case_ref": "a"*64,
                "public_url": "https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555",
                "details": {"hearing_type":"hearing","hearing_date":"2027-01-01","hearing_time":None,
                            "room":"12","plaintiffs":["SYNTHETIC_PUBLIC_NAME"],"defendants":[],
                            "participants_complete":False},
                "notes":"SYNTHETIC_PRIVATE_MARKER"}]}

        self.server = L.PersonalLanServer(None, guard, host="192.168.10.2",
                                          now=lambda: self.now, snapshot_provider=snapshot)
        # Native ephemeral cryptographic identity is real; HTTP layer is a stub.
        self.patches = [patch.object(L, "_Server", FakeHttp),
                        patch.object(wifi.Identity, "ssl_context", return_value=object())]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.server.start()
        self.addCleanup(self.server.stop)

    def invite(self):
        return {k:v[0] for k,v in parse_qs(urlsplit(self.server.issue_qr().code).query).items()}

    def call(self, method, path, device, token, schema=3):
        response=[]
        self.server._dispatch(method,path,device,"Bearer "+token,
                              lambda status,body:response.append((status,json.loads(body))),schema=schema)
        self.assertEqual(len(response),1)
        return response[0]

    def claim(self,q):
        st,body=self.call("POST","/api/personal/pair",q["d"],q["t"])
        self.assertEqual(st,200)
        return body["token"]

    def read(self,q,token,schema=3,node=None):
        return self.call("GET","/api/personal/snapshot?node_id="+(node or q["n"])+"&after=0",q["d"],token,schema)

    def decrypt(self,q,env):
        row=env["items"][0]
        blob=base64.b64decode(row["blob_b64"])
        key=base64.urlsafe_b64decode(q["k"]+"=")
        aad=f"courtmon-personal/3|{q['n']}|{row['upload_id']}".encode("ascii")
        return json.loads(AESGCM(key).decrypt(blob[:12],blob[12:],aad)),row,blob,key

    def test_replayed_invite_has_only_one_winner_under_concurrent_claim(self):
        q=self.invite()
        barrier=threading.Barrier(3)
        results=[]
        def attempt():
            barrier.wait(timeout=2)
            results.append(self.call("POST","/api/personal/pair",q["d"],q["t"]))
        threads=[threading.Thread(target=attempt,daemon=True) for _ in range(2)]
        for t in threads:t.start()
        barrier.wait(timeout=2)
        for t in threads:t.join(timeout=2)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(sorted(status for status,_ in results),[200,403])
        self.assertEqual(self.reads,0)
        self.assertEqual(self.server.status()["devices"],1)

    def test_revoked_unused_invite_and_all_grants_no_read_or_guard(self):
        a,b,c=self.invite(),self.invite(),self.invite()
        token=self.claim(a)
        self.assertEqual(self.server.revoke(b["d"]),1)
        before=self.guard_calls
        self.assertEqual(self.call("POST","/api/personal/pair",b["d"],b["t"])[0],403)
        self.assertEqual(self.guard_calls,before)
        self.assertEqual(self.server.revoke(),2)
        self.assertEqual(self.read(a,token)[0],403)
        self.assertEqual(self.call("POST","/api/personal/pair",c["d"],c["t"])[0],403)
        self.assertEqual(self.guard_calls,before)
        self.assertEqual(self.reads,0)

    def test_stolen_expired_code_and_wrong_device_token_never_touch_source(self):
        a,b=self.invite(),self.invite()
        self.now+=L.INVITE_SECONDS
        before=self.guard_calls
        self.assertEqual(self.call("POST","/api/personal/pair",a["d"],a["t"])[0],403)
        self.assertEqual(self.call("POST","/api/personal/pair",b["d"],a["t"])[0],403)
        self.assertEqual(self.guard_calls,before)
        self.assertEqual(self.reads,0)

    def test_access_expires_while_provider_is_reading_and_no_sequence_advance(self):
        q=self.invite();token=self.claim(q)
        orig=self.server.snapshot_provider
        def expiring(node,upload):
            result=orig(node,upload)
            self.now+=61  # _checked caps current request lease to 60 seconds
            return result
        self.server.snapshot_provider=expiring
        st,body=self.read(q,token)
        self.assertEqual((st,body),(403,{}))
        self.assertEqual(self.server._devices[q["d"]].sequence,0)
        self.server.snapshot_provider=orig
        self.assertEqual(self.read(q,token)[1]["items"][0]["server_seq"],1)

    def test_authorization_revoked_or_guard_account_switched_before_read(self):
        q=self.invite();token=self.claim(q)
        self.until=self.now
        self.assertEqual(self.read(q,token),(403,{}))
        self.until=self.now+120
        self.binding="different-account"
        self.assertEqual(self.read(q,token),(403,{}))
        self.assertEqual(self.reads,0)

    def test_wrong_node_and_wrong_key_do_not_expose_snapshot(self):
        a,b=self.invite(),self.invite()
        token=self.claim(a)
        before=self.guard_calls
        self.assertEqual(self.read(a,token,node=b["n"]+"-spoof")[0],404)
        self.assertEqual(self.guard_calls,before)
        st,env=self.read(a,token)
        self.assertEqual(st,200)
        snap,row,blob,key=self.decrypt(a,env)
        self.assertEqual(snap["v"],3)
        self.assertNotIn("SYNTHETIC_PRIVATE",json.dumps(snap))
        for wrong_key,wrong_node,wrong_record,bad_blob in (
            (base64.urlsafe_b64decode(b["k"]+"="),a["n"],row["upload_id"],blob),
            (key,a["n"]+"-spoof",row["upload_id"],blob),
            (key,a["n"],str(uuid.uuid4()),blob),
            (key,a["n"],row["upload_id"],blob[:-1]+bytes([blob[-1]^1])),
        ):
            with self.assertRaises(P.MobileError):
                P.decrypt_snapshot(wrong_key,wrong_node,wrong_record,bad_blob)

    def test_restart_new_tls_pin_node_and_old_access_denied(self):
        a=self.invite();token=self.claim(a)
        st,env=self.read(a,token)
        self.assertEqual(st,200)
        self.server.stop()
        self.assertEqual(self.read(a,token),(403,{}))
        self.server.start()
        b=self.invite()
        self.assertNotEqual(a["fp"],b["fp"])
        self.assertNotEqual(a["n"],b["n"])
        self.assertNotEqual(a["k"],b["k"])
        before=self.guard_calls
        self.assertEqual(self.read(a,token),(403,{}))
        self.assertEqual(self.call("POST","/api/personal/pair",a["d"],a["t"]),(403,{}))
        self.assertEqual(self.guard_calls,before)
        new=self.claim(b)
        self.assertEqual(self.read(b,new)[1]["items"][0]["server_seq"],1)

    def test_v5_by_ungranted_device_never_contains_details(self):
        q=self.invite();token=self.claim(q)
        # Before schema5 introduction requests are rejected; after negotiation
        # a default/ungranted server may return the established v4 subset.
        st,body=self.read(q,token,5)
        if st==400:
            self.assertEqual(body,{})
            self.assertEqual(self.reads,0)
        else:
            self.assertEqual(st,200)
            snap,_,_,_=self.decrypt(q,body)
            self.assertIn(snap["v"],(3,4))
            self.assertNotIn("details",snap["cases"][0])
            self.assertNotIn("SYNTHETIC_PUBLIC_NAME",json.dumps(snap))
        st,env=self.read(q,token,3)
        self.assertEqual(st,200)
        snap,_,_,_=self.decrypt(q,env)
        self.assertNotIn("details",snap["cases"][0])

    def test_http_body_headers_duplicate_or_conflicting_fail_before_dispatch(self):
        from email.message import Message
        import io
        from types import SimpleNamespace
        from unittest.mock import Mock
        for headers in ([("Content-Length","0"),("Content-Length","0")],
                        [("Content-Length","0"),("Content-Length","9")],
                        [("Transfer-Encoding","chunked")]):
            msg=Message()
            for name,value in headers:
                msg[name]=value
            dispatch=Mock()
            response=Mock()
            fake=SimpleNamespace(headers=msg, command="GET",path="/api/personal/snapshot",
                server=SimpleNamespace(owner=SimpleNamespace(_dispatch=dispatch)),
                send_response=response,send_header=Mock(),end_headers=Mock(),wfile=io.BytesIO())
            L._Handler._route(fake)
            response.assert_called_once_with(400)
            dispatch.assert_not_called()

    def test_http_success_has_no_store_and_lease_never_exceeds_paid_term(self):
        from email.message import Message
        import io
        from types import SimpleNamespace
        from unittest.mock import Mock
        q=self.invite();token=self.claim(q)
        self.paid=self.until=self.now+41
        msg=Message()
        msg["Content-Length"]="0"
        msg["Authorization"]="Bearer "+token
        msg["X-CourtMon-Install-Id"]=q["d"]
        response,headers=Mock(),Mock()
        fake=SimpleNamespace(headers=msg,command="GET",
            path="/api/personal/snapshot?node_id="+q["n"]+"&after=0",
            server=SimpleNamespace(owner=self.server),send_response=response,
            send_header=headers,end_headers=Mock(),wfile=io.BytesIO())
        L._Handler._route(fake)
        response.assert_called_once_with(200)
        headers.assert_any_call("Cache-Control","no-store")
        body=json.loads(fake.wfile.getvalue())
        self.assertEqual(body["access"]["access_until"],self.now+41)
        self.assertEqual(body["access"]["subscription_until"],self.paid)
        self.assertEqual(body["access"]["checked_at"],self.now)
        self.assertFalse("SYNTHETIC_PRIVATE_MARKER" in str(body))

    def test_details_scope_frozen_per_invite_and_disabling_suppresses_granted_phone(self):
        old_invite=self.invite()
        old_paired=self.invite();old_token=self.claim(old_paired)
        # Defensive simulation of a caller expanding current source scope:
        # earlier QR possession must not implicitly grant broader access.
        self.server._allow_public_details=True
        paired_late=self.claim(old_invite)
        for qr,token in ((old_invite,paired_late),(old_paired,old_token)):
            st,body=self.read(qr,token,5)
            self.assertEqual(st,200)
            visible,_,_,_=self.decrypt(qr,body)
            self.assertEqual(visible["v"],4)
            self.assertNotIn("details",visible["cases"][0])
        grant=self.invite();grant_token=self.claim(grant)
        before=self.guard_calls
        self.assertEqual(self.read(grant,old_token,5),(403,{}))
        self.assertEqual(self.guard_calls,before)
        st,body=self.read(grant,grant_token,5)
        self.assertEqual(st,200)
        snap,_,_,_=self.decrypt(grant,body)
        self.assertEqual(snap["v"],5)
        self.assertEqual(snap["cases"][0]["details"]["plaintiffs"],["SYNTHETIC_PUBLIC_NAME"])
        self.server._allow_public_details=False
        st,body=self.read(grant,grant_token,5)
        self.assertEqual(st,200)
        snap,_,_,_=self.decrypt(grant,body)
        self.assertEqual(snap["v"],4)
        self.assertNotIn("details",snap["cases"][0])

    def test_v5_projection_data_error_is_not_revocation_and_no_sequence_advance(self):
        self.server._allow_public_details=True
        q=self.invite();token=self.claim(q)
        orig=self.server.snapshot_provider
        def malformed(node,upload):
            obj=orig(node,upload)
            obj["cases"][0]["details"]["hearing_type"]="invalid-unknown-enum"
            return obj
        self.server.snapshot_provider=malformed
        self.assertEqual(self.read(q,token,5),(422,{}))
        self.assertEqual(self.server._devices[q["d"]].sequence,0)
        self.server.snapshot_provider=orig
        with patch.object(P,"MAX_BYTES",32):
            self.assertEqual(self.read(q,token,5),(422,{}))
        self.assertEqual(self.server._devices[q["d"]].sequence,0)
        # The existing same grant remains valid for a later valid read.
        st,body=self.read(q,token,5)
        self.assertEqual(st,200)
        self.assertEqual(body["items"][0]["server_seq"],1)

    def test_stop_signal_during_provider_does_not_release_ciphertext(self):
        q=self.invite();token=self.claim(q)
        orig=self.server.snapshot_provider
        def stopping(node,upload):
            result=orig(node,upload)
            self.server._stop.set()
            return result
        self.server.snapshot_provider=stopping
        self.assertEqual(self.read(q,token),(403,{}))
        self.assertEqual(self.server._devices[q["d"]].sequence,0)


if __name__ == "__main__":
    unittest.main()
