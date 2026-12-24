"""Synthetic no-socket personal LAN protocol tests."""
import base64
import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager, closing
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from courtmon import personal_lan as L
from courtmon.personal_lan_crypto import decrypt_snapshot

NOW=1_800_000_000


class PersonalLanTests(unittest.TestCase):
    def setUp(self):
        self.now=NOW
        self.binding="fixture-account"
        self.reads=0
        self.entered=0
        @contextmanager
        def guard():
            self.entered+=1
            try:yield (self.binding,self.now+3600,self.now+3600)
            finally:self.entered-=1
        def provider(node,upload):
            self.reads+=1
            self.assertEqual(self.entered,1)
            return {"generated":NOW-3601,"cases":[{"number":"A-1","court_name":"Test","instance":"First",
                              "next_hearing":"2027-01-15","client":"PRIVATE_MARK",
                              "path":"PRIVATE_PATH"}],"extra":"PRIVATE_EXTRA"}
        self.server=L.PersonalLanServer(None,guard,host="192.168.10.2",now=lambda:self.now,
                                       snapshot_provider=provider)
        # No socket/server listener; exercise same boundary as the TLS handler.
        self.server._http=object()
        self.server._binding=self.binding
        self.server._origin="https://192.168.10.2:8799"
        self.server._pin="a"*64
        self.server._node="p-fixture"

    def invite(self):
        return {k:v[0] for k,v in parse_qs(urlsplit(self.server.issue_qr().code).query).items()}

    def call(self,method,path,device,token,schema=3):
        responses=[]
        self.server._dispatch(method,path,device,"Bearer "+token,
                              lambda status,body:responses.append((status,json.loads(body))),schema=schema)
        self.assertEqual(len(responses),1)
        return responses[0]

    def claim(self,qr):
        status,body=self.call("POST","/api/personal/pair",qr["d"],qr["t"])
        self.assertEqual(status,200)
        return body["token"]

    def read(self,qr,token,schema=3):
        return self.call("GET","/api/personal/snapshot?node_id="+qr["n"]+"&after=0",qr["d"],token,schema)

    def test_one_use_invite_device_scope_encryption_and_revocation(self):
        a,b=self.invite(),self.invite()
        self.assertNotEqual(a["d"],b["d"]);self.assertNotEqual(a["k"],b["k"])
        self.assertEqual(self.read(a,a["t"])[0],403)
        token=self.claim(a)
        self.assertEqual(self.call("POST","/api/personal/pair",a["d"],a["t"])[0],403)
        self.assertEqual(self.read(b,token)[0],403)
        self.assertEqual(self.call("POST","/commands",a["d"],token)[0],404)
        self.assertEqual(self.reads,0)
        status,env=self.read(a,token)
        self.assertEqual(status,200)
        row=env["items"][0]
        self.assertEqual(row["server_seq"],1)
        blob=base64.b64decode(row["blob_b64"])
        self.assertEqual(row["sha256"],hashlib.sha256(blob).hexdigest())
        key=base64.urlsafe_b64decode(a["k"]+"=")
        snap=decrypt_snapshot(key,a["n"],row["upload_id"],blob)
        self.assertEqual(snap["generated"],NOW-3601)
        self.assertEqual(set(snap["cases"][0]),{"number","court_name","instance","next_hearing"})
        self.assertNotIn("PRIVATE",json.dumps(snap))
        self.assertEqual(self.read(a,token)[1]["items"][0]["server_seq"],2)
        self.server.revoke(a["d"])
        self.assertEqual(self.read(a,token)[0],403)

    def test_expired_invite_and_account_switch(self):
        a=self.invite()
        self.now+=L.INVITE_SECONDS
        self.assertEqual(self.call("POST","/api/personal/pair",a["d"],a["t"])[0],403)
        b=self.invite();token=self.claim(b)
        self.binding="other-account"
        self.assertEqual(self.read(b,token)[0],403)
        self.assertEqual(self.reads,0)

    def test_private_ip_admission(self):
        for bad in ("127.0.0.1","0.0.0.0","8.8.8.8","172.32.0.1","192.168.00.1","::1","router.local"):
            with self.subTest(bad=bad),self.assertRaises(L.LanError):
                L.PersonalLanServer(None,None,host=bad)
        for good in ("10.0.0.1","172.31.0.1","192.168.1.1"):
            self.assertTrue(L.private_ipv4(good))

    def test_default_provider_selects_only_four_fields_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"synthetic.db"
            with closing(sqlite3.connect(p)) as c,c:
                c.executescript("CREATE TABLE courts(id INTEGER,name TEXT); INSERT INTO courts VALUES(1,'Test');"
                    "CREATE TABLE cases(id INTEGER,number TEXT,court_id INTEGER,instance TEXT,next_hearing TEXT,secret TEXT);"
                    "INSERT INTO cases VALUES(1,'A',1,'First','2027-01-15','SECRET');")
            before=p.read_bytes()
            self.server.db_path=p
            self.assertEqual(self.server._snapshot("node","upload"),{"cases":[
                {"number":"A","court_name":"Test","instance":"First","next_hearing":"2027-01-15"}]})
            self.assertEqual(p.read_bytes(),before)


    def test_schema4_negotiated_public_target_not_sent_to_old_client(self):
        ref="a"*64;url="https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef"
        original=self.server.snapshot_provider
        def provider(node,upload):
            snap=original(node,upload)
            row=snap["cases"][0]
            row.update(case_ref=ref,public_url=url,uid="77RS0001-01-2026-000001-01")
            # Cross a clock second in the provider; valid generation time must survive.
            self.now+=1;snap["generated"]=self.now
            return snap
        self.server.snapshot_provider=provider
        qr=self.invite();token=self.claim(qr)
        def decoded(schema):
            status,env=self.read(qr,token,schema)
            self.assertEqual(status,200)
            row=env["items"][0]
            key=base64.urlsafe_b64decode(qr["k"]+"=")
            # v4 uses same authenticated envelope/AAD but an explicit schema number.
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            blob=base64.b64decode(row["blob_b64"])
            snap=json.loads(AESGCM(key).decrypt(blob[:12],blob[12:],
                f"courtmon-personal/3|{qr['n']}|{row['upload_id']}".encode("ascii")))
            self.assertEqual(snap["v"],schema)
            self.assertEqual(snap["generated"],self.now)
            self.assertLessEqual(snap["generated"],env["access"]["checked_at"])
            return snap["cases"][0]
        self.assertNotIn("public_url",decoded(3))
        # Validators in stable_lan_snapshot enforce source address and UID.
        row=decoded(4)
        self.assertEqual(row["case_ref"],ref);self.assertEqual(row["public_url"],url)
        self.assertNotIn("client",row)
        # No explicit detail scope: an upgraded phone still gets basic v4.
        status,env=self.read(qr,token,5)
        self.assertEqual(status,200)
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        row=env["items"][0];blob=base64.b64decode(row["blob_b64"])
        snap=json.loads(AESGCM(base64.urlsafe_b64decode(qr["k"]+"=")).decrypt(blob[:12],blob[12:],
            f"courtmon-personal/3|{qr['n']}|{row['upload_id']}".encode("ascii")))
        self.assertEqual(snap["v"],4)
        self.assertNotIn("details",snap["cases"][0])

    def test_schema5_public_details_grant_and_transient_projection_errors(self):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        original=self.server.snapshot_provider
        details={"hearing_type":"preliminary","hearing_date":"2027-01-15","hearing_time":"10:30","room":"SYN_ROOM",
                 "plaintiffs":["SYN_PLAINTIFF_"+str(i) for i in range(501)],"defendants":["SYN_DEFENDANT"],
                 "participants_complete":True,"plaintiff_total":501}
        def provider(node,upload):
            snap=original(node,upload)
            row=snap["cases"][0]
            row.update(case_ref="a"*64,public_url="https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef",details=details)
            return snap
        self.server.snapshot_provider=provider
        basic=self.invite();basic_token=self.claim(basic)
        self.server._allow_public_details=True
        full=self.invite();full_token=self.claim(full)
        def decoded(qr,token,schema):
            status,env=self.read(qr,token,schema);self.assertEqual(status,200)
            row=env["items"][0];blob=base64.b64decode(row["blob_b64"])
            return json.loads(AESGCM(base64.urlsafe_b64decode(qr["k"]+"=")).decrypt(blob[:12],blob[12:],
                f"courtmon-personal/3|{qr['n']}|{row['upload_id']}".encode("ascii")))
        self.assertEqual(decoded(basic,basic_token,5)["v"],4)
        self.assertNotIn("details",decoded(full,full_token,4)["cases"][0])
        self.assertNotIn("details",decoded(full,full_token,3)["cases"][0])
        snap=decoded(full,full_token,5)
        self.assertEqual(snap["v"],5);self.assertEqual(snap["cases"][0]["details"],details)
        self.assertNotIn("PRIVATE",json.dumps(snap))
        details["private_note"]="SECRET"
        self.assertEqual(self.read(full,full_token,5)[0],422) # invalid projection is not revocation
        details.pop("private_note")
        self.assertEqual(decoded(full,full_token,5)["cases"][0]["details"],details)
        self.server._allow_public_details=False
        self.assertEqual(decoded(full,full_token,5)["v"],4)


    def test_bad_snapshot_projection_does_not_revoke_pairing(self):
        qr=self.invite();token=self.claim(qr)
        original=self.server.snapshot_provider
        self.assertEqual(self.read(qr,token)[1]["items"][0]["server_seq"],1)
        malformed=[
            None,
            {},
            {"cases":None},
            {"cases":{}},
            {"cases":""},
            {"cases":[{}]},
            {"cases":[],"generated":True},
            {"cases":[],"generated":NOW+1},
        ]
        for body in malformed:
            with self.subTest(body=body):
                self.server.snapshot_provider=lambda node,upload:body
                self.assertEqual(self.read(qr,token),(503,{}))
                self.assertEqual(self.server._devices[qr["d"]].sequence,1)
        self.server.snapshot_provider=original
        self.assertEqual(self.read(qr,token)[1]["items"][0]["server_seq"],2)
        self.server.revoke(qr["d"])
        self.assertEqual(self.read(qr,token),(403,{}))

    def test_provider_read_or_seal_failure_returns_unavailable(self):
        from unittest.mock import patch
        qr=self.invite();token=self.claim(qr)
        original=self.server.snapshot_provider
        for failure in (OSError("private"),ValueError("private"),L.P.MobileError("private")):
            with self.subTest(kind=type(failure).__name__):
                def fail(node,upload):
                    raise failure
                self.server.snapshot_provider=fail
                self.assertEqual(self.read(qr,token),(503,{}))
        self.server.snapshot_provider=original
        with patch.object(L.P,"_seal",side_effect=L.P.MobileError("private")):
            self.assertEqual(self.read(qr,token),(503,{}))
        self.assertEqual(self.read(qr,token)[1]["items"][0]["server_seq"],1)

    def test_expired_or_stopped_during_projection_remains_denied(self):
        qr=self.invite();token=self.claim(qr)
        def late_bad(node,upload):
            self.now+=60
            return {}
        self.server.snapshot_provider=late_bad
        self.assertEqual(self.read(qr,token),(403,{}))
        def stopped_bad(node,upload):
            self.server._stop.set()
            return {}
        self.server.snapshot_provider=stopped_bad
        self.assertEqual(self.read(qr,token),(403,{}))

    def test_valid_empty_case_list_and_transport_write_failure(self):
        qr=self.invite();token=self.claim(qr)
        self.server.snapshot_provider=lambda node,upload:{"cases":[]}
        status,env=self.read(qr,token)
        self.assertEqual(status,200)
        row=env["items"][0]
        snap=decrypt_snapshot(base64.urlsafe_b64decode(qr["k"]+"="),qr["n"],row["upload_id"],base64.b64decode(row["blob_b64"]))
        self.assertEqual(snap["cases"],[])
        writes=[]
        def closed(status,body):
            writes.append(status)
            raise OSError("closed")
        self.server._dispatch("GET","/api/personal/snapshot?node_id="+qr["n"]+"&after=0",qr["d"],"Bearer "+token,closed)
        self.assertEqual(writes,[200])
