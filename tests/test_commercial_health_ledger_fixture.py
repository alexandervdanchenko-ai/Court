"""Native Windows synthetic DPAPI/ACL attempt ledger tests."""
from dataclasses import replace
import os
from pathlib import Path
import threading
import unittest
import uuid
from unittest.mock import patch

from courtmon import commercial_health_ledger_fixture as L
from courtmon.commercial_health_contract import (
    PreparedSwitch, SignedVersionIdentity, ProcessIdentity, StartupHealthFixture,
)

P=SignedVersionIdentity("1.2.3-b100","11"*32,"22"*32,"33"*32)
T=SignedVersionIdentity("1.2.4-b101","44"*32,"55"*32,"66"*32)
PLAN=PreparedSwitch("77"*32,P,T,"88"*32)
PROC=ProcessIdentity(42,1234567,T.executable_sha256)


def challenge(plan=PLAN):
    return StartupHealthFixture(plan,now=lambda:100).launch(PROC)


class PureLedgerTests(unittest.TestCase):
    def test_scope_and_vid_key_stable_across_manifest_reissue_and_nonce(self):
        a=challenge();b=challenge()
        self.assertNotEqual(a.attempt_id,b.attempt_id)
        self.assertEqual(L._key(a),L._key(b))
        c=challenge(replace(PLAN,target=replace(T,signed_manifest_sha256="99"*32)))
        self.assertEqual(L._key(a),L._key(c))
        d=challenge(replace(PLAN,scope_digest="99"*32))
        self.assertNotEqual(L._key(a),L._key(d))
        self.assertEqual(L._payload(a)["edition"],"commercial")


@unittest.skipUnless(os.name=="nt" and os.environ.get("COURTMON_HEALTH_LEDGER_FIXTURE")=="1",
                     "explicit Windows synthetic DPAPI fixture only")
class NativeLedgerTests(unittest.TestCase):
    def setUp(self):
        self.c=challenge()
        self.path=Path("D:\\")/(L.PREFIX+uuid.uuid4().hex)
        self.ledger=L.ProtectedAttemptLedgerFixture(self.path,create=True)
        self.record,self.marker=self.ledger._paths(self.c)
        self.extra=self.path/"hardlink-fixture.dpapi"
        self.addCleanup(self.cleanup)

    def cleanup(self):
        # Only exact known own fixture names; no recursive delete.
        with self.ledger.held():
            for p in (self.extra,self.record,self.marker):
                if p.parent!=self.path:raise AssertionError("Unexpected cleanup path")
                p.unlink(missing_ok=True)
        self.path.rmdir()

    def reopen(self):
        return L.ProtectedAttemptLedgerFixture(self.path,expected_identity=self.ledger.identity)

    def test_protected_prepare_reopen_consume_and_replay_denied(self):
        self.ledger.prepare(self.c)
        b=self.record.read_bytes()
        self.assertTrue(b.startswith(b"dpapi:v1:"))
        self.assertNotIn(self.c.secret.hex().encode(),b)
        again=self.reopen()
        again.verify_prepared(self.c)
        again.consume_once(self.c)
        self.assertTrue(self.marker.read_bytes().startswith(b"dpapi:v1:"))
        third=self.reopen()
        for op in (third.verify_prepared,third.consume_once,third.prepare):
            with self.assertRaises(L.LedgerError):op(self.c)
        # Replacing a retained prepared blob, or losing it completely, does
        # not remove the independently retained consumption marker.
        self.record.write_bytes(b)
        with self.assertRaises(L.LedgerError):third.consume_once(self.c)
        self.record.unlink()
        with self.assertRaises(L.LedgerError):third.prepare(challenge())

    def test_real_child_process_consumes_and_parent_cannot_repeat(self):
        import json
        import subprocess
        import sys
        self.ledger.prepare(self.c)
        # Synthetic key only, private stdin. No actual app launch, environment
        # key or command-line key; base Python avoids a venv redirector process.
        child=r"""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from courtmon import commercial_health_ledger_fixture as L
from courtmon.commercial_health_contract import SignedVersionIdentity,PreparedSwitch,ProcessIdentity,HealthChallenge
obj=json.load(sys.stdin)
p=PreparedSwitch(obj["scope"],SignedVersionIdentity(*obj["previous"]),
                 SignedVersionIdentity(*obj["target"]),obj["backup"])
c=HealthChallenge(obj["attempt"],p,ProcessIdentity(*obj["process"]),bytes.fromhex(obj["secret"]))
l=L.ProtectedAttemptLedgerFixture(obj["path"],expected_identity=tuple(obj["identity"]))
l.verify_prepared(c)
l.consume_once(c)
"""
        obj=L._payload(self.c)
        obj.update(path=str(self.path),identity=self.ledger.identity)
        out=subprocess.run([sys._base_executable,"-I","-B","-c",child],
            input=json.dumps(obj).encode("ascii"),
            cwd=str(Path(L.__file__).resolve().parents[1]),stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=10,creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(out.returncode,0)
        with self.assertRaises(L.LedgerError):self.reopen().consume_once(self.c)

    def test_wrong_expected_directory_identity_and_wrong_nonce(self):
        self.ledger.prepare(self.c)
        with self.assertRaises(L.LedgerError):
            L.ProtectedAttemptLedgerFixture(self.path,expected_identity=(0,0,0))
        with self.assertRaises(L.LedgerError):self.reopen().verify_prepared(challenge())
        reissued=challenge(replace(PLAN,target=replace(T,signed_manifest_sha256="99"*32)))
        with self.assertRaises(L.LedgerError):self.reopen().prepare(reissued)
        self.reopen().verify_prepared(self.c)

    def test_plaintext_and_hardlink_rejected(self):
        self.ledger.prepare(self.c)
        b=self.record.read_bytes()
        self.record.write_bytes(b"synthetic plaintext")
        with self.assertRaises(L.LedgerError):self.reopen().verify_prepared(self.c)
        self.record.write_bytes(b)
        os.link(self.record,self.extra)
        with self.assertRaises(L.LedgerError):self.reopen().verify_prepared(self.c)
        self.extra.unlink()
        self.reopen().verify_prepared(self.c)

    def test_valid_ciphertext_with_inherited_unprotected_acl_denied(self):
        # A normal inherited file is not the explicit owner/protected DACL
        # required by the fixture even if its DPAPI payload is correct.
        self.record.write_bytes(L._seal(L._payload(self.c)))
        with self.assertRaises(L.LedgerError):self.reopen().verify_prepared(self.c)
        with self.assertRaises(L.LedgerError):self.reopen().prepare(self.c)

    def test_reparse_file_denied_if_windows_allows_synthetic_symlink(self):
        self.ledger.prepare(self.c)
        self.record.rename(self.extra)
        try:
            self.record.symlink_to(self.extra)
        except OSError:
            self.extra.rename(self.record)
            self.skipTest("Native symlink creation unavailable without privilege change")
        with self.assertRaises(L.LedgerError):self.reopen().verify_prepared(self.c)

    def test_incomplete_marker_denies_consumption(self):
        self.ledger.prepare(self.c)
        with self.ledger.held() as volume:
            self.ledger.native.create(self.marker,b"partial",volume)
        with self.assertRaises(L.LedgerError):self.reopen().verify_prepared(self.c)
        with self.assertRaises(L.LedgerError):self.reopen().consume_once(self.c)

    def test_protection_failure_leaves_no_file(self):
        with patch.object(L.secretstore,"protect",return_value="plaintext"):
            with self.assertRaises(L.LedgerError):self.ledger.prepare(self.c)
        self.assertFalse(self.record.exists())
        self.ledger.prepare(self.c)

    def test_concurrent_consumption_one_winner(self):
        self.ledger.prepare(self.c)
        a,b=self.reopen(),self.reopen()
        barrier=threading.Barrier(3)
        results=[]
        def consume(ledger):
            barrier.wait(timeout=5)
            try:
                ledger.consume_once(self.c)
                results.append(True)
            except L.LedgerError:
                results.append(False)
        threads=[threading.Thread(target=consume,args=(x,),daemon=True) for x in (a,b)]
        for t in threads:t.start()
        barrier.wait(timeout=5)
        for t in threads:t.join(timeout=5)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(sorted(results),[False,True])

    def test_held_directory_rejects_rename_and_stable_name(self):
        # Rename of own empty fixture only; if native share denial unexpectedly
        # fails, restore exact original path before reporting a failed test.
        other=Path("D:\\")/(L.PREFIX+uuid.uuid4().hex)
        with self.ledger.held():
            try:self.path.rename(other)
            except OSError:pass
            else:
                other.rename(self.path)
                self.fail("Held fixture directory allowed rename")
        self.assertFalse(other.exists())
        with self.assertRaises(L.LedgerError):
            L._path(Path("D:\\")/"CourtMonitor-commercial")


if __name__=="__main__":
    unittest.main()
