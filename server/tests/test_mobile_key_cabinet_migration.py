"""Isolated SQLite and ephemeral Ed25519 fixtures for dormant cabinet migration."""
import base64
import hashlib
import sqlite3
import unittest
from datetime import datetime, timezone
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import mobile_key_authority as M, mobile_cabinet_wire as C

NOW=1800000000
PHONE="fixture_phone_0001"
RAW="pm2_"+"a"*43
NONCE=base64.urlsafe_b64encode(b"a"*16).decode().rstrip("=")
EMAIL="fixture@example.invalid"

class FixtureAccounts:
    """Synthetic storage/account boundary; genuine SQLite and device proof below."""
    def __init__(self):
        self.db=sqlite3.connect(":memory:")
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("CREATE TABLE personal_accounts(id INTEGER PRIMARY KEY,firm_id INTEGER,email TEXT,password_hash TEXT);"
          "CREATE TABLE account_sessions(token_hash TEXT PRIMARY KEY,account_id INTEGER,kind TEXT,revoked_at INTEGER,expires_at INTEGER);"
          "INSERT INTO personal_accounts VALUES(1,2,'fixture@example.invalid','fixture-password');")
        self.st=self
        self.kind="trial"
        self.active=True
    def now(self): return NOW
    def personal_entitlement(self, firm, now):
        assert firm==2
        return dict(active=self.active,subscription_kind=self.kind,effective_until=None if self.kind=="complimentary" else
            datetime.fromtimestamp(NOW+7200,timezone.utc).replace(tzinfo=None))
    def _bump(self,*args): return True

class CabinetMigrationTests(unittest.TestCase):
    def setUp(self):
        self.accounts=FixtureAccounts()
        self.old=M.MobileKeyAuthority(self.accounts,enabled=True)
        self.device=Ed25519PrivateKey.generate()
        self.signer=Ed25519PrivateKey.generate()
        pub=self.device.public_key().public_bytes_raw()
        self.accounts.db.execute("INSERT INTO mobile_key_sessions VALUES(?,?,?,?,?,?)",
          (1,M._digest(RAW,M._MOBILE),PHONE,pub,hashlib.sha256(pub).hexdigest(),NOW+86400))
        self.accounts.db.commit()
    def tearDown(self): self.accounts.db.close()
    def request(self,a,scope="cabinet"):
        return a.request_challenge(RAW,PHONE,scope,M.cabinet_payload(NONCE,"fixture"))
    def issue(self,a,req,signer=None,proof=None):
        return a.issue_cabinet(RAW,PHONE,req["nonce"],proof or self.device.sign(req["transcript"]),NONCE,
            key_id="fixture",signer=signer or self.signer.sign)
    def verify(self,result):
        expected=C.CabinetRequest("fixture",PHONE,hashlib.sha256(b"courtmon-phone-cabinet-grant/1\0"+RAW.encode()).hexdigest(),NONCE,EMAIL)
        return C.verify_cabinet_wire(M.canonical(result),expected,now=NOW,pinned_key=self.signer.public_key())
    def test_explicit_migration_preserves_status_and_phone(self):
        with self.assertRaises(M.Unavailable):self.request(self.old)
        pending=self.request(self.old,"status")
        oldrow=tuple(self.accounts.db.execute("SELECT * FROM mobile_key_requests").fetchone())
        a=M.MobileKeyAuthority(self.accounts,enabled=True,cabinet_enabled=True)
        self.assertEqual(oldrow,tuple(self.accounts.db.execute("SELECT * FROM mobile_key_requests").fetchone()))
        self.assertEqual(a.issue_status(RAW,PHONE,pending["nonce"],self.device.sign(pending["transcript"]),NONCE,key_id="fixture",signer=self.signer.sign)["payload"]["access_until"],NOW+60)
        self.assertEqual(self.verify(self.issue(a,self.request(a))).kind,"trial")
    def test_wrong_scope_and_wrong_proof(self):
        a=M.MobileKeyAuthority(self.accounts,enabled=True,cabinet_enabled=True);r=self.request(a,"status")
        with self.assertRaises(M.Unavailable):self.issue(a,r)
        a.issue_status(RAW,PHONE,r["nonce"],self.device.sign(r["transcript"]),NONCE,key_id="fixture",signer=self.signer.sign)
        r=self.request(a)
        with self.assertRaises(M.Unavailable):self.issue(a,r,proof=Ed25519PrivateKey.generate().sign(r["transcript"]))
        self.assertEqual(self.verify(self.issue(a,r)).kind,"trial")
        with self.assertRaises(M.Unavailable):self.issue(a,r)
    def test_owner_finite_and_failed_sign_consumed(self):
        a=M.MobileKeyAuthority(self.accounts,enabled=True,cabinet_enabled=True);self.accounts.kind="complimentary"
        req=self.request(a);verified=self.verify(self.issue(a,req));self.assertEqual(verified.access_until,NOW+900)
        req=self.request(a)
        with self.assertRaises(M.Unavailable):self.issue(a,req,signer=lambda _:b"invalid")
        with self.assertRaises(M.Unavailable):self.issue(a,req)
    def test_denial_and_migration_refusal(self):
        self.accounts.db.execute("CREATE INDEX extra_fixture ON mobile_key_requests(scope)")
        self.accounts.db.commit()
        with self.assertRaises(M.Unavailable):M.MobileKeyAuthority(self.accounts,enabled=True,cabinet_enabled=True)
        self.accounts.db.execute("DROP INDEX extra_fixture");self.accounts.db.commit()
        a=M.MobileKeyAuthority(self.accounts,enabled=True,cabinet_enabled=True)
        req=self.request(a);self.accounts.active=False
        with self.assertRaises(M.Unavailable):self.issue(a,req)
        with self.assertRaises(M.Unavailable):self.request(a)
