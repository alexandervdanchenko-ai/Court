"""Synthetic-only staff enrollment contract; not imported by the application.

All credentials and sink contents are ephemeral test values, never real users.
No CLI, network, disk database, production staff store or route is invoked.
"""
import base64
import contextlib
import hashlib
import hmac
import io
import secrets
import threading
import unittest

from cryptography.fernet import Fernet
from admincenter.staff_mfa import new_seed, matching_step, totp_for

NOW=1_800_000_000


class MemoryHandoff:
    """Test double for an independently reviewed protected local handoff.

    This is not a trusted production transport. Only the exact fixture-issued
    object/capability can enter the synthetic enrollment procedure.
    """
    def __init__(self):
        self.payload=None
        self.fail=False
        self.calls=0

    def deliver(self, capability, payload):
        self.calls+=1
        self.payload=payload
        if self.fail:
            raise OSError("fixture uncertain")
        return capability


class PendingEnrollment:
    """One bounded fixture attempt; no production DB or authorization authority."""
    def __init__(self, sink):
        if type(sink) is not MemoryHandoff:
            raise PermissionError("fixture refused")
        self.sink=sink
        self.capability=object()
        self.cipher=Fernet(Fernet.generate_key())
        self.pepper=secrets.token_bytes(32)
        self.lock=threading.Lock()
        self.state="new"
        self.encrypted=None
        self.expires=None
        self.failures=0
        self.last_step=-1
        self.backup_digests=set()
        self.session_epoch=0
        self.enabled=False

    def _digest(self,value):
        return hmac.digest(self.pepper, value.encode("ascii"), "sha256")

    def start(self, capability, now):
        with self.lock:
            if capability is not self.capability or self.state!="new":
                raise PermissionError("fixture refused")
            self.state="delivering"  # consume before uncertain external handoff
            self.expires=now+300
            seed,self.encrypted=new_seed(self.cipher)
            try:
                if self.sink.deliver(capability, {"seed":seed}) is not capability:
                    raise RuntimeError("fixture uncertain")
            except Exception:
                self.state="abandoned"
                self.encrypted=None
                return False
            self.state="pending"
            return True

    def confirm(self, capability, otp, now):
        with self.lock:
            if capability is not self.capability or self.state!="pending":
                return False
            if now>=self.expires:
                self.state="abandoned"; self.encrypted=None
                return False
            step=matching_step(self.cipher,self.encrypted,otp,now)
            if step is None or step<=self.last_step:
                self.failures+=1
                if self.failures>=5:
                    self.state="abandoned";self.encrypted=None
                return False
            self.last_step=step
            # The protected backup delivery must be acknowledged before enabling.
            # Uncertain partial delivery cannot be retried under this attempt.
            codes=[secrets.token_hex(16) for _ in range(4)]
            self.state="delivering-backup"
            try:
                if self.sink.deliver(capability,{"backup_codes":tuple(codes)}) is not capability:
                    raise RuntimeError("fixture uncertain")
            except Exception:
                self.state="abandoned";self.encrypted=None
                return False
            self.backup_digests={self._digest(code) for code in codes}
            self.state="active"
            self.enabled=True
            return True

    def recover(self, capability, code):
        """A backup code cannot establish an owner session or authorize actions."""
        with self.lock:
            if (capability is not self.capability or not self.enabled or self.state!="active"
                    or type(code) is not str or len(code)!=32
                    or any(c not in "0123456789abcdef" for c in code)):
                return False
            supplied=self._digest(code)
            found=next((x for x in self.backup_digests if hmac.compare_digest(x,supplied)),None)
            if found is None:
                return False
            self.backup_digests.clear()
            self.enabled=False
            self.state="recovery-locked"
            self.encrypted=None
            self.session_epoch+=1
            return True  # locked for separately authorized reset, not authenticated


def current_test_code(handoff, now=NOW):
    encoded=handoff.payload["seed"]
    seed=base64.b32decode(encoded+"="*((-len(encoded))%8))
    return totp_for(seed,now//30)


class EnrollmentFixtureTests(unittest.TestCase):
    def setUp(self):
        self.sink=MemoryHandoff()
        self.attempt=PendingEnrollment(self.sink)
        self.cap=self.attempt.capability

    def test_exact_capability_one_time_seed_pending(self):
        with self.assertRaises(PermissionError):
            self.attempt.start(object(),NOW)
        self.assertEqual(self.sink.calls,0)
        self.assertTrue(self.attempt.start(self.cap,NOW))
        self.assertFalse(self.attempt.enabled)
        self.assertNotIn(self.sink.payload["seed"],self.attempt.encrypted)
        with self.assertRaises(PermissionError):
            self.attempt.start(self.cap,NOW)
        self.assertEqual(self.sink.calls,1)

    def test_wrong_and_expired_confirmation_fail_closed(self):
        self.attempt.start(self.cap,NOW)
        self.assertFalse(self.attempt.confirm(object(),current_test_code(self.sink),NOW))
        self.assertFalse(self.attempt.confirm(self.cap,current_test_code(self.sink,NOW+300),NOW+300))
        self.assertFalse(self.attempt.enabled)
        self.assertIsNone(self.attempt.encrypted)

    def test_five_wrong_attempts_abandon(self):
        self.attempt.start(self.cap,NOW)
        for _ in range(5):self.assertFalse(self.attempt.confirm(self.cap,"invalid",NOW))
        self.assertFalse(self.attempt.enabled)
        self.assertEqual(self.attempt.state,"abandoned")

    def test_uncertain_seed_not_reissued(self):
        self.sink.fail=True
        self.assertFalse(self.attempt.start(self.cap,NOW))
        self.assertFalse(self.attempt.enabled)
        with self.assertRaises(PermissionError):self.attempt.start(self.cap,NOW)
        self.assertEqual(self.sink.calls,1)

    def test_uncertain_backup_never_enables(self):
        self.attempt.start(self.cap,NOW)
        code=current_test_code(self.sink)
        self.sink.fail=True
        self.assertFalse(self.attempt.confirm(self.cap,code,NOW))
        self.assertFalse(self.attempt.enabled)
        self.assertEqual(self.attempt.backup_digests,set())
        self.assertFalse(self.attempt.confirm(self.cap,code,NOW))

    def test_otp_proof_backup_digest_and_no_std_stream(self):
        stdout,stderr=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(stderr):
            self.assertTrue(self.attempt.start(self.cap,NOW))
            code=current_test_code(self.sink)
            self.assertTrue(self.attempt.confirm(self.cap,code,NOW))
        self.assertEqual(stdout.getvalue()+stderr.getvalue(),"")
        self.assertTrue(self.attempt.enabled)
        self.assertEqual(len(self.attempt.backup_digests),4)
        self.assertTrue(all(type(x) is bytes and len(x)==32 for x in self.attempt.backup_digests))
        self.assertFalse(self.attempt.confirm(self.cap,code,NOW))

    def test_backup_recovery_locks_and_revokes_not_login(self):
        self.attempt.start(self.cap,NOW)
        self.attempt.confirm(self.cap,current_test_code(self.sink),NOW)
        code=self.sink.payload["backup_codes"][0]
        self.assertFalse(self.attempt.recover(object(),code))
        self.assertFalse(self.attempt.recover(self.cap,"invalid"))
        self.assertTrue(self.attempt.recover(self.cap,code))
        self.assertFalse(self.attempt.enabled)
        self.assertEqual(self.attempt.session_epoch,1)
        self.assertEqual(self.attempt.backup_digests,set())
        self.assertFalse(self.attempt.recover(self.cap,code))

    def test_duplicate_concurrent_confirm_once(self):
        self.attempt.start(self.cap,NOW)
        code=current_test_code(self.sink)
        results=[]
        threads=[threading.Thread(target=lambda:results.append(self.attempt.confirm(self.cap,code,NOW))) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(2)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(sorted(results),[False,True])
        self.assertEqual(self.sink.calls,2)


if __name__=="__main__":unittest.main()
