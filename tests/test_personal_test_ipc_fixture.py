"""Synthetic-only native IPC fixture; no production pipe or client connections."""
import os
import unittest
import uuid
from courtmon import personal_test_ipc_fixture as ipc
from courtmon import personal_test_scope as scope


class PersonalTestIpcFixtureTests(unittest.TestCase):
    def test_refuses_stable_production_remote_and_bad_names_before_native(self):
        for name in (
            "CourtMonitor", scope.TEST_NAMESPACE + "-0123456789abcdef",
            r"\\.\pipe\CourtMonitor", r"\\other\pipe\synthetic",
            ipc.FIXTURE_PREFIX + "A" * 32, ipc.FIXTURE_PREFIX + "a" * 31,
            ipc.FIXTURE_PREFIX + "a" * 32 + r"\extra", None,
        ):
            with self.subTest(category=str(type(name))), self.assertRaises(scope.PersonalTestScopeError):
                with ipc.observe_exclusive_fixture(name):
                    self.fail("Unexpected fixture reservation")

    def test_fixture_name_and_protected_descriptor_are_exact(self):
        name = ipc.FIXTURE_PREFIX + "a" * 32
        self.assertEqual(ipc._fixture_path(name), "\\\\.\\pipe\\" + name)
        sid = "S-1-5-21-1-2-3-1001"
        self.assertEqual(ipc._fixture_descriptor(sid),
                         "O:" + sid + "D:P(A;;FA;;;" + sid + ")(A;;FA;;;SY)(A;;FA;;;BA)")
        with self.assertRaises(scope.PersonalTestScopeError):
            ipc._fixture_descriptor(sid + ")(A;;FA;;;WD)")

    @unittest.skipUnless(os.name == "nt" and os.environ.get("COURTMON_OWNER_IPC_FIXTURE") == "1",
                         "explicit Windows synthetic IPC diagnostic only")
    def test_native_first_instance_exclusion_descriptor_pid_and_handle_close(self):
        name = ipc.FIXTURE_PREFIX + uuid.uuid4().hex
        with ipc.observe_exclusive_fixture(name) as ev:
            self.assertTrue(ev.server_is_current_process)
            self.assertTrue(ev.protected_descriptor_matches)
            self.assertTrue(ev.one_server_instance)
            with self.assertRaises(ipc.PipeUnavailable):
                with ipc.observe_exclusive_fixture(name):
                    self.fail("Second owner unexpectedly acquired the same name")
        # Own handle closure is checked by the primitive. Windows may still
        # report a recently closed name busy; never try to reclaim it.
        # A fresh unique name proves independent safe reservation, not reuse.
        with ipc.observe_exclusive_fixture(ipc.FIXTURE_PREFIX + uuid.uuid4().hex) as ev:
            self.assertTrue(ev.one_server_instance)


if __name__ == "__main__":
    unittest.main()
