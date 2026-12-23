"""Synthetic only; native pipe and child process fixture opt in."""
import os
import unittest

from courtmon import personal_test_ipc_peer_fixture as peer
from courtmon import personal_test_scope as scope


class PeerFixtureTests(unittest.TestCase):
    def test_identity_validation_rejects_mismatches(self):
        same = ("S-1-5-21-1-2-3-1001", 7, (123, 0))
        peer._require_peer(42, 42, same, same)
        for pid, candidate in (
            (43, same),
            (42, ("S-1-5-21-1-2-3-1002", 7, (123, 0))),
            (42, (same[0], 8, (123, 0))),
            (42, (same[0], 7, (124, 0))),
            (42, (same[0], None, same[2])),
        ):
            with self.subTest(category="mismatch"), self.assertRaises(scope.PersonalTestScopeError):
                peer._require_peer(42, pid, same, candidate)

    @unittest.skipUnless(os.name == "nt" and os.environ.get("COURTMON_OWNER_IPC_FIXTURE") == "1",
                         "explicit Windows synthetic IPC diagnostic only")
    def test_native_owned_child_pid_user_session_and_authentication(self):
        evidence = peer.observe_owned_peer_fixture()
        self.assertTrue(evidence.exclusive_server)
        self.assertTrue(evidence.server_pid_verified_by_child)
        self.assertTrue(evidence.client_pid_matches_owned_child)
        self.assertTrue(evidence.same_user)
        self.assertTrue(evidence.same_windows_session)
        self.assertTrue(evidence.same_authentication_id)


if __name__ == "__main__":
    unittest.main()
