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
        self.stage=root/("CourtMonitor-Commercial-Data-b65213" if self._testMethodName.startswith("test_current_") else "owner-migration-stage-signed"); self.stage.mkdir()
        self.now=1800000000
        self.lic=lic
        self.email="owner-fixture@example.invalid"
        self.key=Ed25519PrivateKey.generate()
        def replace(m,n,v):
            p=patch.object(m,n,v);p.start();self.addCleanup(p.stop)
        self._real_pointer_path=paths._pointer_path
        self._real_pointer_file=datamove.pointer_file
        self._real_home_env=product_scope.home_env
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


    @contextlib.contextmanager
    def normal_selection(self, *, others=(), override=""):
        from courtmon import paths,product_scope,datamove
        install=product_scope.local_root()
        install.mkdir(exist_ok=True)
        with patch.object(paths,"_pointer_path",self._real_pointer_path), \
             patch.object(datamove,"pointer_file",self._real_pointer_file), \
             patch.object(product_scope,"home_env",self._real_home_env), \
             patch.object(datamove,"other_processes",return_value=list(others)), \
             patch.dict(__import__("os").environ,{"COURTMON_COMMERCIAL_HOME":override,"COURTMON_HOME":""}):
            yield install/"home.txt"

    def select(self,result,**kwargs):
        return transfer.select_imported_profile(self.dest,self.stage,owner_email=self.email,
            receipt_sha256=result["receipt_sha256"],confirmed=True,**kwargs)

    def test_select_normal_launch_path(self):
        result=self.transfer()
        from courtmon import paths,product_scope
        with self.normal_selection() as pointer:
            self.assertEqual(self.select(result),self.stage)
            self.assertEqual(pointer.read_text(encoding="utf-8"),str(self.stage))
            self.assertEqual(pointer.stat().st_nlink,1)
            self.assertEqual(paths.app_dir(),self.stage)
            self.assertEqual(paths.db_path(),self.stage/"court_monitor.db")
            self.assertEqual(paths.cases_root(),self.stage/"owner-import-assets")
            self.assertEqual(product_scope.run_value(),"CourtMonitorCommercial")
            with self.assertRaises(ValueError):self.select(result)
        self.verify_unchanged()

    def test_select_conflicting_default_refused(self):
        from courtmon import paths,product_scope
        result=self.transfer()
        with self.normal_selection() as pointer:
            default=paths.documents_dir()/product_scope.documents_folder()
            default.mkdir(parents=True)
            marker=default/"court_monitor.db";marker.write_bytes(b"fixture-existing-profile")
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
            self.assertEqual(marker.read_bytes(),b"fixture-existing-profile")
        self.verify_unchanged()

    def test_select_existing_pointer_refused(self):
        result=self.transfer()
        with self.normal_selection() as pointer:
            pointer.write_text(str(self.stage),encoding="utf-8")
            before=pointer.read_bytes()
            with self.assertRaises(ValueError):self.select(result)
            self.assertEqual(pointer.read_bytes(),before)
        self.verify_unchanged()

    def test_select_busy_refused(self):
        result=self.transfer()
        with self.normal_selection(others=[(123,"app")]) as pointer:
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
        self.verify_unchanged()

    def test_select_override_refused(self):
        result=self.transfer()
        with self.normal_selection(override=str(self.stage)) as pointer:
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
        self.verify_unchanged()

    def test_select_tampered_asset_refused(self):
        result=self.transfer()
        target=Path(self.dest.conn.execute("SELECT saved_path FROM acts").fetchone()[0])
        target.write_bytes(b"tampered synthetic file")
        with self.normal_selection() as pointer:
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
        self.verify_unchanged()

    def test_select_wrong_receipt_refused(self):
        result=self.transfer()
        result["receipt_sha256"]="0"*64
        with self.normal_selection() as pointer:
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
        self.verify_unchanged()

    def test_select_expired_refused(self):
        result=self.transfer()
        self.now+=4*86400
        with self.normal_selection() as pointer:
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
        self.verify_unchanged()

    def test_select_omission_requires_explicit_review(self):
        self.pdf.with_name(self.pdf.name+".kad-receipt.json").write_text("synthetic")
        result=self.transfer()
        self.assertGreater(result["omitted_references_or_receipts"],0)
        with self.normal_selection() as pointer:
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
            self.assertEqual(self.select(result,accept_omissions=True),self.stage)
        self.verify_unchanged()


    def test_select_same_count_business_edit_refused(self):
        result=self.transfer()
        self.dest.conn.execute("UPDATE cases SET number='other-synthetic'")
        self.dest.conn.commit()
        with self.normal_selection() as pointer:
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
        self.verify_unchanged()

    def test_select_extra_asset_refused(self):
        result=self.transfer()
        (self.stage/"owner-import-assets"/"unexpected.pdf").write_bytes(b"synthetic extra")
        with self.normal_selection() as pointer:
            with self.assertRaises(ValueError):self.select(result)
            self.assertFalse(pointer.exists())
        self.verify_unchanged()

    def test_select_pointer_creation_race_never_overwrites(self):
        import os
        result=self.transfer()
        original=os.link
        def race(src,dst):
            Path(dst).write_bytes(b"fixture-other-pointer")
            return original(src,dst)
        with self.normal_selection() as pointer, patch.object(transfer.os,"link",side_effect=race):
            with self.assertRaises(FileExistsError):self.select(result)
            self.assertEqual(pointer.read_bytes(),b"fixture-other-pointer")
            self.assertEqual(list(pointer.parent.glob(".owner-select-*")),[])
        self.verify_unchanged()


    def current_rollback(self):
        p=self.stage.parent/"private-current-rollback.sqlite"
        with contextlib.closing(sqlite3.connect(p)) as dest:
            self.dest.conn.backup(dest)
        return p,hashlib.sha256(p.read_bytes()).hexdigest()

    @contextlib.contextmanager
    def current_selection(self, *, others=(), override=""):
        with self.normal_selection(others=others,override=override) as pointer:
            pointer.write_text(str(self.stage),encoding="utf-8")
            yield pointer

    def current_transfer(self, rollback, digest, **kw):
        return transfer.stage_transfer(self.source,self.docs,self.dest,self.stage,[self.pdf],
            owner_email=self.email,confirmed=True,offline_current=True,
            rollback_snapshot=rollback,rollback_sha256=digest,**kw)

    def test_current_signed_success_pointer_and_owner_preserved(self):
        rollback,digest=self.current_rollback()
        with self.current_selection() as pointer:
            previous=pointer.read_bytes()
            result=self.current_transfer(rollback,digest)
            self.assertEqual(result["copied_files"],1)
            self.assertEqual(pointer.read_bytes(),previous)
            self.assertEqual(self.dest.conn.execute("SELECT number FROM cases").fetchone()[0],"SYNTHETIC")
            self.assertEqual(hashlib.sha256(rollback.read_bytes()).hexdigest(),digest)
        self.verify_unchanged()

    def test_current_default_mode_denies_active_profile(self):
        with self.current_selection() as pointer:
            prior=pointer.read_bytes()
            with self.assertRaises(ValueError):self.transfer()
            self.assertEqual(pointer.read_bytes(),prior)
        self.assertFalse((self.stage/"owner-import-assets").exists())
        self.verify_unchanged()

    def test_current_bad_rollback_hash_denied(self):
        rollback,digest=self.current_rollback()
        with self.current_selection() as pointer:
            prior=pointer.read_bytes()
            with self.assertRaises(ValueError):self.current_transfer(rollback,"0"*64)
            self.assertEqual(pointer.read_bytes(),prior)
        self.assertEqual(hashlib.sha256(rollback.read_bytes()).hexdigest(),digest)
        self.assertFalse((self.stage/"owner-import-assets").exists())
        self.verify_unchanged()

    def test_current_other_owner_backup_denied(self):
        rollback,_=self.current_rollback()
        with contextlib.closing(sqlite3.connect(rollback)) as con, con:
            con.execute("UPDATE settings SET value='other-fixture' WHERE key='commercial_profile_owner_v1'")
        digest=hashlib.sha256(rollback.read_bytes()).hexdigest()
        with self.current_selection():
            with self.assertRaises(ValueError):self.current_transfer(rollback,digest)
        self.assertFalse((self.stage/"owner-import-assets").exists())
        self.verify_unchanged()

    def test_current_existing_operation_denied(self):
        rollback,digest=self.current_rollback()
        self.dest.conn.execute("INSERT INTO personal_active_ops(op_id,session_tag,created_at) VALUES('fixture-active','fixture','2027-01-01')")
        self.dest.conn.commit()
        try:
            with self.current_selection():
                with self.assertRaises(ValueError):self.current_transfer(rollback,digest)
            self.assertFalse((self.stage/"owner-import-assets").exists())
            self.assertEqual(self.dest.conn.execute("SELECT op_id FROM personal_active_ops").fetchone()[0],"fixture-active")
        finally:
            self.dest.conn.execute("DELETE FROM personal_active_ops WHERE op_id='fixture-active'")
            self.dest.conn.commit()
        self.verify_unchanged()

    def test_current_other_process_denied(self):
        rollback,digest=self.current_rollback()
        with self.current_selection(others=[(123,"app")]):
            with self.assertRaises(ValueError):self.current_transfer(rollback,digest)
        self.assertFalse((self.stage/"owner-import-assets").exists())
        self.verify_unchanged()

    def test_current_copy_error_rolls_back_own_files_and_rows(self):
        rollback,digest=self.current_rollback()
        original=transfer._copy_file
        def fail(src,dst,created):
            original(src,dst,created)
            raise OSError("fixture disk error after first file")
        with self.current_selection() as pointer, patch.object(transfer,"_copy_file",side_effect=fail):
            prior=pointer.read_bytes()
            with self.assertRaises(OSError):self.current_transfer(rollback,digest)
            self.assertEqual(pointer.read_bytes(),prior)
        self.assertFalse((self.stage/"owner-import-assets").exists())
        self.assertEqual(self.dest.conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0],0)
        self.assertEqual(hashlib.sha256(rollback.read_bytes()).hexdigest(),digest)
        self.verify_unchanged()

    def test_current_override_denied(self):
        rollback,digest=self.current_rollback()
        with self.current_selection(override=str(self.stage)):
            with self.assertRaises(ValueError):self.current_transfer(rollback,digest)
        self.assertFalse((self.stage/"owner-import-assets").exists())
        self.verify_unchanged()


    def _partial_source(self, *, bad_url=False, outside=True):
        foreign=self.stage.parent/"cloud-not-traversed"/"fixture"
        with contextlib.closing(sqlite3.connect(self.source)) as con, con:
            url="https://invalid.example.invalid" if bad_url else "https://fixture.sudrf.ru/"
            con.execute("INSERT INTO courts(id,name,region,platform,url,enabled,level,vnkod) VALUES(50000,?,?,?,?,?,?,?)",
                         ("Synthetic District Court","Fixture Region","sudrf",url,1,"district","01RS0001"))
            con.execute("UPDATE cases SET court_id=50000 WHERE id=1")
            if outside:
                con.execute("UPDATE cases SET folder=? WHERE id=1",(str(foreign),))
                con.execute("INSERT INTO case_folders(id,case_id,path,is_primary) VALUES(1,1,?,1)",(str(foreign),))
        self.before=hashlib.sha256(self.source.read_bytes()).digest()
        return foreign

    def test_current_reviewed_partial_court_mapping_and_omission(self):
        original=self._partial_source()
        rollback,digest=self.current_rollback()
        omission=rollback.parent/"owner-copy-omissions-fixture.json"
        with self.current_selection() as pointer:
            previous=pointer.read_bytes()
            result=self.current_transfer(rollback,digest,reviewed_partial=True,omission_receipt=omission)
            self.assertEqual(pointer.read_bytes(),previous)
        self.assertEqual(result["added_courts"],1)
        self.assertEqual(result["omitted_references_or_receipts"],2)
        case=self.dest.conn.execute("SELECT court_id,folder FROM cases").fetchone()
        self.assertIsNone(case[1]);self.assertGreater(case[0],0);self.assertNotEqual(case[0],50000)
        court=self.dest.conn.execute("SELECT name,url FROM courts WHERE id=?",(case[0],)).fetchone()
        self.assertEqual(tuple(court),("Synthetic District Court","https://fixture.sudrf.ru/"))
        self.assertEqual(self.dest.conn.execute("SELECT count(*) FROM case_folders").fetchone()[0],0)
        import json
        record=json.loads(omission.read_text(encoding="utf-8"))
        self.assertEqual(len(record["paths"]),2)
        self.assertTrue(all(x["original"]==str(original) for x in record["paths"]))
        self.assertFalse(original.exists())
        self.verify_unchanged()

    def test_current_partial_unverified_court_url_refused(self):
        self._partial_source(bad_url=True)
        rollback,digest=self.current_rollback()
        omission=rollback.parent/"owner-copy-omissions-fixture.json"
        with self.current_selection():
            with self.assertRaises(ValueError):
                self.current_transfer(rollback,digest,reviewed_partial=True,omission_receipt=omission)
        self.assertFalse(omission.exists())
        self.assertEqual(self.dest.conn.execute("SELECT count(*) FROM cases").fetchone()[0],0)
        self.verify_unchanged()

    def test_current_partial_requires_private_new_omission_receipt(self):
        self._partial_source()
        rollback,digest=self.current_rollback()
        omission=self.docs/"owner-copy-omissions-fixture.json"
        with self.current_selection():
            with self.assertRaises(ValueError):
                self.current_transfer(rollback,digest,reviewed_partial=True,omission_receipt=omission)
        self.assertFalse(omission.exists())
        self.verify_unchanged()

    def test_current_no_partial_refuses_missing_court(self):
        self._partial_source()
        rollback,digest=self.current_rollback()
        with self.current_selection():
            with self.assertRaises(ValueError):self.current_transfer(rollback,digest)
        self.assertFalse((self.stage/"owner-import-assets").exists())
        self.verify_unchanged()

if __name__=="__main__": unittest.main()
