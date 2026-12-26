import contextlib
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest
from unittest.mock import patch
from courtmon import owner_data_transfer as transfer

class DB:
    def __init__(self,path):
        self.path=path
        self.conn=sqlite3.connect(path)
    def get_setting(self,k,d=""):
        row=self.conn.execute("SELECT value FROM settings WHERE key=?", (k,)).fetchone()
        return row[0] if row else d

def schema(conn, commercial=False):
    for table,cols in transfer.COLUMNS.items():
        fields=[]
        for c in cols:
            if c=="id": f='"id" INTEGER PRIMARY KEY'
            elif c in ("case_id","court_id","group_id","subcase_id"): f='"'+c+'" INTEGER'
            else: f='"'+c+'" TEXT'
            fields.append(f)
        conn.execute(f'CREATE TABLE "{table}" ({",".join(fields)})')
    conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
    conn.execute("CREATE TABLE license_state(id INTEGER PRIMARY KEY,blob TEXT)")
    if commercial: conn.execute("CREATE TABLE personal_active_ops(id INTEGER)")
    conn.commit()

class TransferTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name).resolve()
        self.docs=root/"docs"; self.docs.mkdir()
        self.source=root/"personal.db"
        stage=root/"owner-migration-stage-test"; stage.mkdir()
        self.stage=stage
        self.dest=DB(stage/"court_monitor.db")
        self.addCleanup(self.dest.conn.close)
        schema(self.dest.conn,True)
        self.dest.conn.execute("INSERT INTO courts(id,name) VALUES(90,'Court')")
        self.dest.conn.execute("INSERT INTO settings VALUES('install_id','test-install')")
        self.dest.conn.execute("INSERT INTO settings VALUES('commercial_profile_owner_v1','owner')")
        self.dest.conn.execute("INSERT INTO settings VALUES('account_session_token','destination-only')")
        self.dest.conn.execute("INSERT INTO license_state VALUES(1,'signed-destination')")
        self.dest.conn.commit()
        self.pdf=self.docs/"act.pdf"; self.pdf.write_bytes(b"%PDF-1.0 synthetic %%EOF")
        with contextlib.closing(sqlite3.connect(self.source)) as s, s:
            schema(s)
            s.execute("INSERT INTO courts (id,name) VALUES(9,'Court')")
            s.execute("INSERT INTO cases(id,category,court_id,folder) VALUES(1,'civil',9,?)",(str(self.docs),))
            s.execute("INSERT INTO acts(id,case_id,saved_path) VALUES(1,1,?)",(str(self.pdf),))
            s.execute("INSERT INTO settings VALUES('esia_password','do-not-copy')")
            s.execute("INSERT INTO settings VALUES('toolbar_labels','0')")
            s.execute("INSERT INTO license_state VALUES(1,'never-copy')")
        self.before=hashlib.sha256(self.source.read_bytes()).digest()
        @contextlib.contextmanager
        def admitted(db): yield
        self.lic=types.SimpleNamespace(enabled=lambda db:True, SETTING_PROFILE_OWNER="commercial_profile_owner_v1",
            _profile_matches=lambda db,email: email=="owner@example.invalid",
            _profile_owner=lambda email:"owner" if email=="owner@example.invalid" else "",
            _evaluate=lambda db:(False,"",{}),background_allowed=lambda db:True,paid_operation=admitted)
        import courtmon
        self.patch=patch.multiple(courtmon, license=self.lic,
            product_scope=types.SimpleNamespace(commercial=lambda:True,home_env=lambda:"OWNER_MIG_TEST_UNUSED",documents_folder=lambda:"unused"),
            datamove=types.SimpleNamespace(pointer_file=lambda:root/"unused-pointer"),
            paths=types.SimpleNamespace(validate_commercial_home=lambda p:p,_pointer_path=lambda *a,**kw:None,documents_dir=lambda:root), create=True)
        self.patch.start(); self.addCleanup(self.patch.stop)
    def run_transfer(self,files=None,**kw):
        return transfer.stage_transfer(self.source,self.docs,self.dest,self.stage,[self.pdf] if files is None else files,
            owner_email=kw.get("owner","owner@example.invalid"),confirmed=kw.get("confirm",True))
    def unchanged(self):
        self.assertEqual(self.before,hashlib.sha256(self.source.read_bytes()).digest())
        self.assertEqual(self.dest.get_setting("account_session_token"),"destination-only")
        self.assertEqual(self.dest.conn.execute("SELECT blob FROM license_state").fetchone()[0],"signed-destination")
    def test_import(self):
        r=self.run_transfer(); self.assertEqual(r["copied_files"],1)
        self.assertEqual(self.dest.conn.execute("SELECT court_id FROM cases").fetchone()[0],90)
        p=Path(self.dest.conn.execute("SELECT saved_path FROM acts").fetchone()[0])
        self.assertEqual(p.read_bytes(),self.pdf.read_bytes())
        self.assertEqual(self.dest.get_setting("esia_password"),"")
        self.assertEqual(self.dest.get_setting("toolbar_labels"),"0")
        self.unchanged()
    def test_wrong_owner(self):
        with self.assertRaises(ValueError): self.run_transfer(owner="other")
        self.assertFalse((self.stage/"owner-import-assets").exists()); self.unchanged()
    def test_no_confirmation(self):
        with self.assertRaises(ValueError): self.run_transfer(confirm=False)
        self.unchanged()
    def test_expired(self):
        self.lic._evaluate=lambda db:(True,"expired",None)
        with self.assertRaises(ValueError): self.run_transfer()
        self.unchanged()
    def test_nonempty(self):
        self.dest.conn.execute("INSERT INTO cases(id,category) VALUES(2,'civil')"); self.dest.conn.commit()
        with self.assertRaises(ValueError): self.run_transfer()
        self.unchanged()
    def test_incompatible_kad(self):
        self.pdf.with_name(self.pdf.name+".kad-receipt.json").write_text("synthetic")
        r=self.run_transfer(); self.assertEqual(r["copied_files"],0)
        self.assertIsNone(self.dest.conn.execute("SELECT saved_path FROM acts").fetchone()[0])
        self.assertGreater(r["omitted_references_or_receipts"],0); self.unchanged()
    def test_external(self):
        x=self.docs.parent/"other.pdf"; x.write_bytes(b"synthetic")
        with self.assertRaises(ValueError): self.run_transfer([x])
        self.unchanged()
    def test_failure_after_copy(self):
        with patch.object(transfer,"_copy_file",side_effect=OSError("test")):
            with self.assertRaises(OSError): self.run_transfer()
        self.assertFalse((self.stage/"owner-import-assets").exists());self.unchanged()
    def test_lease_changes(self):
        orig=self.lic._evaluate; count=0
        def evaluate(db):
            nonlocal count
            count+=1
            return orig(db) if count<3 else (True,"expired",None)
        self.lic._evaluate=evaluate
        with self.assertRaises(ValueError): self.run_transfer()
        self.assertEqual(self.dest.conn.execute("SELECT count(*) FROM cases").fetchone()[0],0)
        self.assertFalse((self.stage/"owner-import-assets").exists());self.unchanged()


class SignedOwnerTransferTests(unittest.TestCase):
    """Actual server-issued complimentary lease and client SQLite/permit guard.

    Only the OS credential encryption primitive and active-profile path
    discovery are fixture substitutions. Signing, verifier, grant, account
    admission, paid_operation and database triggers are real source.
    """
    def setUp(self):
        import sys
        from datetime import datetime, timezone
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from courtmon import license as lic, build_config, paths, product_scope, datamove, secretstore
        from courtmon.db import Database
        server = Path(__file__).resolve().parents[1] / "server"
        sys.path.insert(0,str(server))
        self.addCleanup(sys.path.remove,str(server))
        from admincenter import accounts, keys, owner_complimentary as Owner
        from admincenter.storage import Storage
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name).resolve()
        self.docs=root/"docs"; self.docs.mkdir()
        self.pdf=self.docs/"act.pdf"; self.pdf.write_bytes(b"%PDF-1.0 synthetic %%EOF")
        self.source=root/"personal.db"
        self.stage=root/"owner-migration-stage-signed"; self.stage.mkdir()
        self.now=1800000000
        self.lic=lic
        self.email="owner-fixture@example.invalid"
        self.key=Ed25519PrivateKey.generate()
        def replace(m,n,v):
            p=patch.object(m,n,v);p.start();self.addCleanup(p.stop)
        replace(lic,"COMMERCIAL_BUILD",True)
        replace(build_config,"COMMERCIAL_BUILD",True)
        replace(lic,"_utcnow",lambda:datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None))
        replace(lic,"SERVER_PUBLIC_KEY_PEM",self.key.public_key().public_bytes(
            serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
        replace(secretstore,"available",lambda:True)
        replace(secretstore,"_call",lambda op,data:b"fixture:"+data if op=="CryptProtectData" else data[8:])
        # Permit real commercial identity; only path discovery is fixture-local.
        replace(product_scope,"local_root",lambda:root/"CourtMonitor-commercial")
        replace(paths,"documents_dir",lambda:root/"Documents")
        replace(paths,"_pointer_path",lambda *a,**kw:None)
        replace(datamove,"pointer_file",lambda:root/"commercial-pointer")
        replace(product_scope,"home_env",lambda:"CM_MIGRATION_FIXTURE_UNUSED_ENV")
        replace(keys,"load_private",lambda:self.key)
        st=Storage(root/"server-fixture.sqlite")
        self.addCleanup(st.close_current)
        self.st=st
        fp=lambda email:Owner.fingerprint(email,b"synthetic-only-fingerprint-material")
        svc=accounts.Accounts(st,clock=lambda:self.now,owner_email_fingerprint=fp)
        st.conn.execute("BEGIN IMMEDIATE")
        Owner.install_schema(st.conn)
        Owner.authorize_locked(st.conn,email_fingerprint=fp(self.email),authorization_ref="fixture",now=self.now)
        st.conn.commit()
        challenge=svc.challenge(self.email,"register","192.0.2.1")
        self.assertIsNotNone(challenge)
        svc.complete_challenge(challenge[1],"synthetic-password-only","register","192.0.2.1")
        self.now+=8*86400
        pc="fixture-migration-pc-0001"
        token,_=svc.login(self.email,"synthetic-password-only","192.0.2.1","desktop",pc)
        lease=svc.desktop_lease(token,pc)
        self.assertEqual(lease["state"],"active")
        self.assertEqual(lease["display_entitlement"]["phase"],"complimentary")
        self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
        self.dest=Database(self.stage/"court_monitor.db")
        self.addCleanup(self.dest.conn.close)
        self.dest.set_setting("install_id",pc)
        self.dest.set_setting(lic.SETTING_ACCOUNT_TOKEN,token)
        self.dest.set_setting(lic.SETTING_ACCOUNT_EMAIL,self.email)
        self.dest.set_setting(lic.SETTING_PROFILE_OWNER,lic._profile_owner(self.email))
        self.dest.set_setting(lic.SETTING_ACCOUNT_STATUS,"active")
        self.assertTrue(lic.apply_license(self.dest,lease["license"])[0])
        self.assertFalse(lic._evaluate(self.dest)[0])
        self.original_security={key:self.dest.get_setting(key) for key in
            ("install_id",lic.SETTING_ACCOUNT_EMAIL,lic.SETTING_PROFILE_OWNER,lic.SETTING_ACCOUNT_STATUS)}
        self.original_license=self.dest.conn.execute("SELECT blob FROM license_state").fetchone()[0]
        # Actual schema/migrations create the synthetic source shape; remove the
        # commercial-only active-operation table, not a real personal database.
        src=Database(self.source)
        try:
            src.conn.execute("DROP TABLE personal_active_ops")
            court=src.conn.execute("SELECT id FROM courts ORDER BY id LIMIT 1").fetchone()[0]
            src.conn.execute("INSERT INTO cases(id,category,court_id,folder,number) VALUES(1,'civil',?,?,?)",
                             (court,str(self.docs),"SYNTHETIC"))
            src.conn.execute("INSERT INTO acts(id,case_id,url,saved_path) VALUES(1,1,'https://court.example.invalid/act',?)",
                             (str(self.pdf),))
            src.conn.execute("INSERT INTO settings(key,value) VALUES('esia_password','fixture-not-copied')")
            src.conn.commit()
        finally:src.conn.close()
        self.before=hashlib.sha256(self.source.read_bytes()).digest()

    def transfer(self,**kwargs):
        return transfer.stage_transfer(self.source,self.docs,self.dest,self.stage,[self.pdf],
            owner_email=kwargs.get("owner",self.email),confirmed=True)

    def verify_unchanged(self):
        self.assertEqual(self.before,hashlib.sha256(self.source.read_bytes()).digest())
        self.assertEqual(self.original_security,{k:self.dest.get_setting(k) for k in self.original_security})
        self.assertEqual(self.original_license,self.dest.conn.execute("SELECT blob FROM license_state").fetchone()[0])
        self.assertEqual(self.dest.conn.execute("SELECT COUNT(*) FROM personal_active_ops").fetchone()[0],0)
        self.assertEqual(self.dest.conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0],0)
        self.assertEqual(self.dest.conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0],0)

    def test_signed_owner_actual_schema(self):
        result=self.transfer()
        self.assertEqual(result["copied_files"],1)
        self.assertEqual(self.dest.conn.execute("SELECT number FROM cases").fetchone()[0],"SYNTHETIC")
        p=Path(self.dest.conn.execute("SELECT saved_path FROM acts").fetchone()[0])
        self.assertEqual(p.read_bytes(),self.pdf.read_bytes())
        self.assertIsNone(self.dest.conn.execute("SELECT value FROM settings WHERE key='esia_password'").fetchone())
        self.verify_unchanged()

    def test_active_sync_denied(self):
        self.dest.conn.execute("INSERT INTO sync_flags(k,v) VALUES('on','1')")
        self.dest.conn.commit()
        with self.assertRaises(ValueError):self.transfer()
        self.assertEqual(self.dest.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0],0)
        self.verify_unchanged()

    def test_unknown_trigger_denied(self):
        self.dest.conn.execute("CREATE TRIGGER unexpected AFTER INSERT ON cases BEGIN SELECT 1; END")
        self.dest.conn.commit()
        with self.assertRaises(ValueError):self.transfer()
        self.assertFalse((self.stage/"owner-import-assets").exists())
        self.verify_unchanged()

    def test_modified_canonical_trigger_denied(self):
        self.dest.conn.execute("DROP TRIGGER sync_cases_ins")
        self.dest.conn.execute("CREATE TRIGGER sync_cases_ins AFTER INSERT ON cases BEGIN SELECT 1; END")
        self.dest.conn.commit()
        with self.assertRaises(ValueError):self.transfer()
        self.verify_unchanged()

    def test_signed_lease_expiry_denied(self):
        self.now+=4*86400
        with self.assertRaises(ValueError):self.transfer()
        self.verify_unchanged()

    def test_wrong_owner_denied(self):
        with self.assertRaises(ValueError):self.transfer(owner="other@example.invalid")
        self.verify_unchanged()

if __name__=="__main__": unittest.main()
