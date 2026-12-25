"""Offline review tests; no Linux privileges, VPS, fixture DB, listener or real paths."""
import hashlib
import os
import pathlib
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import private_staff_bootstrap_review as b

class BootstrapReviewTests(unittest.TestCase):
    def test_metadata(self):
        m=SimpleNamespace(st_mode=stat.S_IFDIR|0o700,st_uid=997,st_gid=988)
        self.assertTrue(b.directory_metadata(m,997,988,{0o700}))
        for mode,uid,gid in ((stat.S_IFLNK|0o700,997,988),(stat.S_IFDIR|0o755,997,988),(stat.S_IFDIR|0o700,0,988),(stat.S_IFDIR|0o700,997,0)):
            self.assertFalse(b.directory_metadata(SimpleNamespace(st_mode=mode,st_uid=uid,st_gid=gid),997,988,{0o700}))
        self.assertTrue(b.ancestor_metadata(SimpleNamespace(st_mode=stat.S_IFDIR|0o755,st_uid=0)))
        self.assertFalse(b.ancestor_metadata(SimpleNamespace(st_mode=stat.S_IFDIR|0o775,st_uid=0)))
        self.assertFalse(b.ancestor_metadata(SimpleNamespace(st_mode=stat.S_IFLNK|0o755,st_uid=0)))

    def test_no_adoption(self):
        b.check_empty([])
        for names in (["foreign"],["staff-pilot.env"],["synthetic-staff.sqlite-wal"]):
            with self.assertRaises(b.Refused):b.check_empty(names)

    def test_reject_unknown_filename_before_io(self):
        with patch.object(b.os,"open") as op:
            with self.assertRaises(b.Refused):b.write_new(7,"../courtlic",b"",997,988)
            op.assert_not_called()

    def test_existing_file_never_overwritten(self):
        with patch.object(b.os,"O_NOFOLLOW",0x20000,create=True), patch.object(b.os,"open",side_effect=FileExistsError) as op:
            with self.assertRaises(FileExistsError):b.write_new(7,"synthetic-signing.pem",b"fixture",997,988)
            self.assertEqual(op.call_args.args[1] & b.os.O_EXCL,b.os.O_EXCL)
            self.assertEqual(op.call_args.kwargs,{"dir_fd":7})

    def test_generated_material_and_env(self):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes,serialization
        from cryptography.fernet import Fernet
        signer,tls,cert,pin,tls_pin,fernet=b.protected_material()
        s=serialization.load_pem_private_key(signer,password=None)
        spki=s.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)
        self.assertEqual(hashlib.sha256(spki).hexdigest(),pin)
        c=x509.load_pem_x509_certificate(cert)
        self.assertEqual(c.fingerprint(hashes.SHA256()).hex(),tls_pin)
        self.assertEqual(c.extensions.get_extension_for_class(x509.SubjectAlternativeName).value,x509.SubjectAlternativeName([x509.DNSName(b.HOST)]))
        self.assertFalse(c.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
        k=serialization.load_pem_private_key(tls,password=None)
        self.assertEqual(c.public_key().public_numbers(),k.public_key().public_numbers())
        Fernet(fernet.encode())
        env=b.service_env(pin,tls_pin,fernet)
        self.assertEqual(len(env),9)
        self.assertEqual(env["ADMINCENTER_DB"],(b.STATE/b.STATE_NAMES[0]).as_posix())
        self.assertNotIn("WEBHOOK_SECRET",env)
        self.assertNotIn("PASSWORD",b.encode_env(env).decode())
        with self.assertRaises(b.Refused):b.encode_env({"BAD":"foo\nBAR=secret"})
        with self.assertRaises(b.Refused):b.service_env("bad",tls_pin,fernet)
    
    def test_network_refused(self):
        for event in ("socket.connect","socket.bind","socket.getaddrinfo","subprocess.Popen","os.system"):
            with self.assertRaises(PermissionError):b.deny_network(event,())

    def test_no_service_process(self):
        with tempfile.TemporaryDirectory() as d:
            p=pathlib.Path(d)/"123"; p.mkdir()
            (p/"status").write_text("Uid:\t1000\t1000\t1000\t1000\n",encoding="ascii")
            b.require_no_service_processes(997,pathlib.Path(d))
            (p/"status").write_text("Uid:\t1000\t997\t997\t997\n",encoding="ascii")
            with self.assertRaises(b.Refused):b.require_no_service_processes(997,pathlib.Path(d))

    def test_bounded_wait_no_kill(self):
        with patch.object(b.os,"WNOHANG",1,create=True):
            self.assertEqual(b.bounded_wait(12,wait=lambda p,f:(12,0),monotonic=lambda:0,sleep=lambda _:None),0)
            clock=iter((0,b.BOOTSTRAP_CHILD_DEADLINE_SECONDS))
            with patch.object(b.os,"kill") as kill:
                with self.assertRaises(b.Refused):b.bounded_wait(12,wait=lambda p,f:(0,0),monotonic=lambda:next(clock),sleep=lambda _:None)
                kill.assert_not_called()

    def test_exact_published_inventory(self):
        # Read only exact D source; never runtime, database or credentials.
        root=pathlib.Path(os.environ["COURTSTAFF_REVIEW_RUNTIME_ROOT"])
        self.assertEqual(len(b.SOURCE_SHA256),37)
        for rel,want in b.SOURCE_SHA256.items():
            self.assertEqual(hashlib.sha256((root/rel).read_bytes()).hexdigest(),want,rel)

if __name__=="__main__":
    unittest.main()
