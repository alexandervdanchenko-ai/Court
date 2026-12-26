"""Synthetic-only read-only commercial provisioning gate tests."""
import hashlib
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import create_app, keys
import deploy_commercial_preflight as stage
from deploy_commercial_provision_guard import inspect_provisioning_target, _snapshot_valid
from test_commercial_startup import fixture_env, metadata, UID

class Admission(unittest.TestCase):
    def setUp(self):
        self.env=fixture_env(STAFF_DASHBOARD_ENABLED="1",
                            STAFF_MFA_FERNET_KEY=Fernet.generate_key().decode(),
                            COURTMON_LICENSE_PUBLIC_KEY_SHA256="1"*64)
        self.snapshot=Mock(return_value=True)
        self.identity=(1,99,1)
    def probe(self,p):
        m=metadata(p);m.st_ino=99
        return m
    def check(self,**changes):
        args=dict(env=self.env,platform="linux",uid=UID,service_user=stage.SERVICE_USER,
                reviewed_db_path=stage.DB_PATH,reviewed_identity=self.identity,
                service_confirmed_offline=True,probe=self.probe,snapshot_check=self.snapshot)
        args.update(changes)
        return inspect_provisioning_target(**args)
    def test_exact_target_and_identity_required(self):
        self.assertTrue(self.check())
        self.snapshot.assert_called_once_with(stage.DB_PATH,stage.KEY_PATH,"1"*64,self.identity)
        self.snapshot.reset_mock()
        for change in ({"reviewed_db_path":"admincenter.db"},
                       {"reviewed_db_path":"/var/lib/courtlic/admincenter.db"},
                       {"reviewed_identity":(1,98,1)},{"reviewed_identity":(1,99,2)},
                       {"reviewed_identity":None},{"service_confirmed_offline":False},
                       {"service_user":"courtlic"},{"uid":0}):
            with self.subTest(change=tuple(change)):self.assertFalse(self.check(**change))
        self.snapshot.assert_not_called()
    def test_config_and_missing_file_denied_before_snapshot(self):
        for envchange in ({"COURTMON_VPS_DEPLOYMENT_STAGE":"licensing-pilot"},
                          {"COURTMON_LICENSE_MODE":"development"},
                          {"ADMINCENTER_DB":"/var/lib/courtlic/admincenter.db"},
                          {"STAFF_DASHBOARD_ENABLED":"0"},{"TOCHKA_TOKEN":"fixture"},
                          {"COURTMON_LICENSE_PUBLIC_KEY_SHA256":""},{"COURTMON_LICENSE_PUBLIC_KEY_SHA256":"bad"}):
            self.assertFalse(self.check(env=dict(self.env,**envchange)))
        for missing in (stage.DB_PATH,stage.KEY_PATH):
            def probe(p):
                if p==missing:raise FileNotFoundError()
                return self.probe(p)
            self.assertFalse(self.check(probe=probe))
        self.snapshot.assert_not_called()
    def test_wrong_owner_and_symlink_refused(self):
        import stat
        for path in (stage.DB_PATH,stage.KEY_PATH):
            for bad_type in ("owner","symlink"):
                def probe(p):
                    m=self.probe(p)
                    if p==path:
                        if bad_type=="owner":m.st_uid=0
                        else:m.st_mode=stat.S_IFLNK|0o777
                    return m
                self.assertFalse(self.check(probe=probe))
        self.snapshot.assert_not_called()
    def test_snapshot_failure_and_exception_fail_closed(self):
        self.snapshot.return_value=False
        self.assertFalse(self.check())
        self.snapshot.side_effect=RuntimeError("fixture")
        self.assertFalse(self.check())

@unittest.skipUnless(os.name=="posix","Linux service permissions")
class Snapshot(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.db=self.root/"synthetic.sqlite";self.key=self.root/"synthetic.pem"
        private=Ed25519PrivateKey.generate()
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development"},clear=True);env.start();self.addCleanup(env.stop)
        with patch.object(keys,"load_private",return_value=private):
            app=create_app(self.db)
            app.config["STORE"].close_current()
        self.key.write_bytes(private.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        self.db.chmod(0o600);self.key.chmod(0o600)
        self.pin=hashlib.sha256(private.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()
    def identity(self):
        m=self.db.stat();return (m.st_dev,m.st_ino,m.st_nlink)
    def observe(self):
        return {p.name:(p.stat().st_size,p.stat().st_mtime_ns,hashlib.sha256(p.read_bytes()).hexdigest())
            for p in self.root.iterdir() if p.is_file()}
    def assert_no_change(self,check):
        before=self.observe();result=check();self.assertEqual(self.observe(),before);return result
    def test_initialized_quiescent_snapshot_readonly(self):
        self.assertTrue(self.assert_no_change(lambda:_snapshot_valid(self.db,self.key,self.pin,self.identity())))
    def test_wrong_pin_missing_and_invalid_db_no_creation(self):
        self.assertFalse(self.assert_no_change(lambda:_snapshot_valid(self.db,self.key,"1"*64,self.identity())))
        path=self.root/"missing.sqlite"
        self.assertFalse(self.assert_no_change(lambda:_snapshot_valid(path,self.key,self.pin,self.identity())))
        self.assertFalse(path.exists())
        invalid=self.root/"invalid.sqlite";invalid.write_bytes(b"x"*200);invalid.chmod(0o600)
        m=invalid.stat()
        self.assertFalse(self.assert_no_change(lambda:_snapshot_valid(invalid,self.key,self.pin,(m.st_dev,m.st_ino,m.st_nlink))))
    def test_reject_sidecars_without_mutating_snapshot(self):
        for suffix in ("-wal","-shm","-journal"):
            path=Path(str(self.db)+suffix);path.write_bytes(b"fixture")
            self.assertFalse(self.assert_no_change(lambda:_snapshot_valid(self.db,self.key,self.pin,self.identity())))
            path.unlink()
    def test_reject_wrong_identity_symlink_and_insecure_mode(self):
        self.assertFalse(self.assert_no_change(lambda:_snapshot_valid(self.db,self.key,self.pin,(1,99,1))))
        alias=self.root/"alias.sqlite";alias.symlink_to(self.db)
        self.assertFalse(self.assert_no_change(lambda:_snapshot_valid(alias,self.key,self.pin,self.identity())))
        self.db.chmod(0o644)
        self.assertFalse(self.assert_no_change(lambda:_snapshot_valid(self.db,self.key,self.pin,self.identity())))

if __name__=="__main__":unittest.main()
