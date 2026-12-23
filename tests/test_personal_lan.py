"""Synthetic no-socket personal LAN protocol tests."""
import base64
import hashlib
import json
import io
from email.message import Message
from types import SimpleNamespace
from unittest.mock import patch
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager, closing
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from courtmon import personal_lan as L
from courtmon.personal_mobile import decrypt_snapshot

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

    def call(self,method,path,device,token,schema=3,offline_copy=False):
        responses=[]
        self.server._dispatch(method,path,device,"Bearer "+token,
                              lambda status,body:responses.append((status,json.loads(body))),schema=schema,offline_copy=offline_copy)
        self.assertEqual(len(responses),1)
        return responses[0]

    def claim(self,qr):
        status,body=self.call("POST","/api/personal/pair",qr["d"],qr["t"])
        self.assertEqual(status,200)
        return body["token"]

    def read(self,qr,token,schema=3,offline_copy=False):
        return self.call("GET","/api/personal/snapshot?node_id="+qr["n"]+"&after=0",qr["d"],token,schema,offline_copy)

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
        self.assertEqual(self.read(qr,token,5)[0],400)

    def with_retention(self,seconds):
        old=self.server
        self.server=L.PersonalLanServer(None,old.guard,host=old.host,now=lambda:self.now,
            snapshot_provider=old.snapshot_provider,offline_copy_seconds=seconds)
        self.server._http=object()
        self.server._binding=self.binding
        self.server._origin=old._origin
        self.server._pin=old._pin
        self.server._node=old._node

    def decoded_copy(self,qr,token,schema=4,offline_copy=True):
        status,env=self.read(qr,token,schema,offline_copy)
        self.assertEqual(status,200)
        row=env["items"][0]
        key=base64.urlsafe_b64decode(qr["k"]+"=")
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        blob=base64.b64decode(row["blob_b64"])
        snap=json.loads(AESGCM(key).decrypt(blob[:12],blob[12:],
            f"courtmon-personal/3|{qr['n']}|{row['upload_id']}".encode("ascii")))
        self.assertEqual(set(env["access"]),{"checked_at","subscription_until","access_until"})
        self.assertEqual(env["access"]["access_until"]-env["access"]["checked_at"],60)
        self.assertEqual(env["access"]["subscription_until"],self.now+3600)
        self.assertNotIn("offline_copy_until",env)
        return snap

    def test_default_no_grant_even_if_new_reader_requests(self):
        old=self.server.snapshot_provider
        def provider(node,upload):
            result=old(node,upload)
            result["offline_copy_until"]=self.now+604800
            return result
        self.server.snapshot_provider=provider
        qr=self.invite();token=self.claim(qr)
        self.assertNotIn("offline_copy_until",self.decoded_copy(qr,token))
        self.assertEqual(self.read(qr,token,3,True)[0],400)
        self.assertEqual(self.read(qr,token,4,1)[0],400)

    def test_explicit_retention_only_negotiated_authenticated_schema4(self):
        for seconds in (86400,604800):
            with self.subTest(seconds=seconds):
                self.with_retention(seconds)
                qr=self.invite();token=self.claim(qr)
                self.assertNotIn("offline_copy_until",self.decoded_copy(qr,token,3,False))
                self.assertNotIn("offline_copy_until",self.decoded_copy(qr,token,4,False))
                copy=self.decoded_copy(qr,token,4,True)
                self.assertEqual(copy["offline_copy_until"],self.now+seconds)
                self.assertEqual(set(copy),{"v","node","upload_id","generated","cases","offline_copy_until"})
                self.assertEqual(copy["generated"],NOW-3601) # backup time remains truthful
                self.assertNotIn("PRIVATE",json.dumps(copy))
                other=self.invite()
                self.assertEqual(self.read(other,token,4,True)[0],403)
                self.now+=10
                self.assertEqual(self.decoded_copy(qr,token)["offline_copy_until"],self.now+seconds)
                self.server.revoke(qr["d"])
                self.assertEqual(self.read(qr,token,4,True)[0],403)

    def test_retention_rejected_for_commercial_or_default_provider(self):
        for value in (True,-1,1,3600,604801,"86400"):
            with self.subTest(value=value),self.assertRaises(L.LanError):
                L.PersonalLanServer(None,self.server.guard,host=self.server.host,
                    snapshot_provider=self.server.snapshot_provider,offline_copy_seconds=value)
        with self.assertRaises(L.LanError):
            L.PersonalLanServer(None,self.server.guard,host=self.server.host,offline_copy_seconds=86400)
        with patch("courtmon.build_config.COMMERCIAL_BUILD",True):
            with self.assertRaises(L.LanError):
                L.PersonalLanServer(None,self.server.guard,host=self.server.host,
                    snapshot_provider=self.server.snapshot_provider,offline_copy_seconds=86400)

    def test_http_negotiation_requires_single_exact_copy_header(self):
        self.with_retention(86400)
        qr=self.invite();token=self.claim(qr)
        def request(schemas=(),copies=(),method="GET"):
            h=object.__new__(L._Handler)
            h.headers=Message()
            h.headers["Authorization"]="Bearer "+token
            h.headers["X-CourtMon-Install-Id"]=qr["d"]
            for v in schemas:h.headers["X-CourtMon-Snapshot-Schema"]=v
            for v in copies:h.headers["X-CourtMon-Offline-Copy"]=v
            h.command=method;h.path="/api/personal/snapshot?node_id="+qr["n"]+"&after=0"
            h.server=SimpleNamespace(owner=self.server);h.wfile=io.BytesIO();status=[]
            h.send_response=lambda code:status.append(code)
            h.send_header=lambda *_:None;h.end_headers=lambda:None
            h._route()
            return status[0],json.loads(h.wfile.getvalue())
        for schemas,copies in (((),("1",)),(("3",),("1",)),(("4",),("1","1")),(("4",),("0",)),(("4","4"),("1",))):
            with self.subTest(schemas=schemas,copies=copies):
                self.assertEqual(request(schemas,copies)[0],400)
        self.assertEqual(request(("4",),())[0],200)
        self.assertEqual(request(("4",),("1",))[0],200)

