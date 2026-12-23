import hashlib,unittest
from dataclasses import replace
from courtmon.personal_lan_storage_gate import *
D=HandleIdentity(1,11)
F=HandleIdentity(1,12)
B=b"dpapi:v1:synthetic-protected"
E=Evidence(D,F,"fixture-owner","fixture-only",True,True,False,1,True,True)
A=Anchor(2,D,F,"fixture-owner","fixture-only",hashlib.sha256(B).hexdigest())
class StorageGateTests(unittest.TestCase):
    def test_exact_record(self):
        self.assertEqual(admit(A,evidence=E,generation=2,protected_bytes=B),B)
    def test_rollback_copy_reparse_and_wrong_acl(self):
        for e in (replace(E,file=HandleIdentity(1,13)),replace(E,directory=HandleIdentity(1,14)),
            replace(E,owner_only_acl=False),replace(E,reparse=True),replace(E,hardlinks=2),
            replace(E,all_components_held=False),replace(E,read_and_acl_same_handle=False),
            replace(E,owner="other"),replace(E,local_fixed_ntfs=False),replace(E,final_path="other")):
            with self.assertRaises(StorageError):admit(A,evidence=e,generation=2,protected_bytes=B)
    def test_generation_and_digest_no_fallback(self):
        for gen,b in ((1,B),(3,B),(2,b"dpapi:v1:old"),(2,b"plaintext")):
            with self.assertRaises(StorageError):admit(A,evidence=E,generation=gen,protected_bytes=b)
        with self.assertRaises(StorageError):admit(None,evidence=E,generation=2,protected_bytes=B)

import os
from pathlib import Path
from courtmon.personal_lan_storage_fixture import held_fixture

@unittest.skipUnless(os.environ.get("COURTMON_FIXTURE_DIR","").startswith("D:\\CourtMonitor-LanOwnerFixture-"),"explicit prepared Windows synthetic fixture only")
class NativeStorageTests(unittest.TestCase):
    def test_same_handle_rollback_copy_hardlink_reparse(self):
        root=Path(os.environ["COURTMON_FIXTURE_DIR"])
        sid=os.environ["COURTMON_FIXTURE_SID"];f=root/"seed.bin"
        with held_fixture(f,root,sid) as (ev,b):
            a=Anchor(2,ev.directory,ev.file,ev.owner,ev.final_path,hashlib.sha256(b).hexdigest())
            self.assertEqual(admit(a,evidence=ev,generation=2,protected_bytes=b),b)
            with self.assertRaises(PermissionError):f.write_bytes(b"dpapi:v1:wrong")
        initial=b
        try:
            f.write_bytes(b"dpapi:v1:old")
            with held_fixture(f,root,sid) as (ev,b):
                with self.assertRaises(StorageError):admit(a,evidence=ev,generation=2,protected_bytes=b)
        finally:f.write_bytes(initial)
        with held_fixture(root/"copy.bin",root,sid) as (ev,copied):
            with self.assertRaises(StorageError):admit(a,evidence=ev,generation=2,protected_bytes=copied)
        link=root/"hard.bin";os.link(f,link)
        try:
            with held_fixture(f,root,sid) as (ev,current):
                with self.assertRaises(StorageError):admit(a,evidence=ev,generation=2,protected_bytes=current)
        finally:link.unlink()
    def test_native_symlink(self):
        root=Path(os.environ["COURTMON_FIXTURE_DIR"]);sid=os.environ["COURTMON_FIXTURE_SID"]
        link=root/"link.bin"
        made=False
        try:
            try:os.symlink(root/"seed.bin",link);made=True
            except OSError:self.skipTest("Windows does not permit synthetic symlink creation")
            with self.assertRaises(StorageError):
                with held_fixture(link,root,sid):pass
        finally:
            if made and link.is_symlink():link.unlink()

    def test_native_junction(self):
        root=Path(os.environ["COURTMON_FIXTURE_DIR"]);sid=os.environ["COURTMON_FIXTURE_SID"]
        link=root/"fixture-junction"
        if not link.exists():self.skipTest("Prepared synthetic junction absent")
        with self.assertRaises(StorageError):
            with held_fixture(link,root,sid):pass

    def test_native_broad_acl(self):
        root=Path(os.environ["COURTMON_FIXTURE_DIR"]);sid=os.environ["COURTMON_FIXTURE_SID"]
        path=root/"badacl.bin"
        if not path.exists():self.skipTest("Prepared broad ACL test file absent")
        with self.assertRaises(StorageError):
            with held_fixture(path,root,sid):pass
