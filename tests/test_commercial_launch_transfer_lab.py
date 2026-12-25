"""Portable stdlib tests. Run from repository root with unittest discover."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
import unittest

import commercial_launch_transfer_lab as lab
import commercial_startup_admission_contract as a

A = b"versions\\0.70.0-b42\\CourtMonitor-0.70.0-b42.exe\r\n"
B = A.replace(b"42", b"43")
PROTOCOL = "overlap/1"


def verified(s):
    return a.SignedTarget(s.root, s.generation, "0.70.0-b42", "a"*64, "b"*64, "c"*64, True)


class Transfer(unittest.TestCase):
    def setUp(self):
        self.lab = lab.Lab()
        self.addCleanup(self.lab.close)
        self.root = self.lab.root
        (self.root / "current").write_bytes(A)
        (self.root / "previous").write_bytes(B)
        (self.root / "rejected").write_bytes(b"0.70.0-b43\n")

    def denied(self, protocol=PROTOCOL, verify=verified, **kw):
        with self.assertRaises(lab.Hold):
            with self.lab.launch(protocol, verify, **kw):
                self.fail("unexpected admission")

    def busy(self, phase):
        with self.assertRaises(lab.Hold, msg=phase):
            with self.lab.maintenance():
                self.fail("overlapping maintenance")

    def test_exclusion_through_ack_then_drain(self):
        phases = []
        def check(phase):
            phases.append(phase)
            self.busy(phase)
        with self.lab.launch(PROTOCOL, verified, check) as peer:
            self.assertTrue(peer.is_alive())
            self.busy("child")
            self.denied()
        self.assertEqual(phases, ["selected", "ready"])
        with self.lab.maintenance():
            self.denied()
        self.assertEqual((self.root / "current").read_bytes(), A)

    def test_no_legacy_downgrade(self):
        for value in (None, False, 1, "legacy", "overlap/2"):
            self.denied(value, lambda _: self.fail("legacy must hold before selection"))

    def test_unresolved_metadata_before_selection(self):
        for name, value in [(lab.PENDING,b""), (lab.INTENT,b"intent"), ("lock",b""),
                            ("previous",A), ("rejected",b"0.70.0-b42\n")]:
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_bytes() if path.exists() else None
                path.write_bytes(value)
                self.denied(verify=lambda _: self.fail("ambiguous state"))
                self.assertEqual(path.read_bytes(), value)
                path.unlink() if original is None else path.write_bytes(original)

    def test_change_during_transfer(self):
        for name, value in [("generation", b"x"*32), ("current",B), ("previous",A),
                            ("rejected",b""), (lab.PENDING,b""), (lab.INTENT,b""), ("lock",b"")]:
            with self.subTest(name=name):
                path = self.root / name
                original = path.read_bytes() if path.exists() else None
                def change(phase):
                    if phase == "ready":
                        path.write_bytes(value)
                self.denied(hook=change)
                self.assertEqual(path.read_bytes(), value)
                path.unlink() if original is None else path.write_bytes(original)
                with self.lab.maintenance():
                    pass

    def test_target_changed(self):
        calls = []
        def verify(s):
            calls.append(s)
            return verified(s) if len(calls)==1 else replace(verified(s), installed_digest="d"*64)
        self.denied(verify=verify)
        self.assertEqual(len(calls), 2)

    def test_dead_or_foreign_child_and_replay(self):
        for mode in ("dead", "foreign", "bad_reply", "race"):
            with self.subTest(mode=mode):
                lease = a.Lease(self.root, (self.root/"generation").read_bytes(), self, object())
                obs = a.LeaseObservation(lease, self, lease.handle, True, True)
                snap = self.lab._snapshot(lease.generation)
                target = verified(snap)
                ticket = a.begin(lease, obs, snap, target, b"z"*32)
                peer = type("Peer", (), {"is_alive":lambda _: mode!="dead"})()
                attempt = lab._Attempt(ticket, peer)
                good = sha256(b"ready"+ticket.challenge).digest()
                def consume(_):
                    try:
                        attempt.consume(b"" if mode=="bad_reply" else good,
                                        object() if mode=="foreign" else peer, obs, snap, target)
                        return 1
                    except lab.Hold:
                        return 0
                with ThreadPoolExecutor(4) as pool:
                    self.assertEqual(sum(pool.map(consume,range(8))), int(mode=="race"))
                with self.assertRaises(lab.Hold):
                    attempt.consume(good, peer, obs, snap, target)

    def test_child_exit_before_ack_releases_both_locks(self):
        self.lab._peer = _exit_before_ack
        self.denied()
        with self.lab.maintenance():
            pass
        self.assertEqual((self.root / "current").read_bytes(), A)

    def test_no_journal_prefix_authorizes_start(self):
        import commercial_update_journal_fixture as j
        identity = j.Identity("1"*64, "2"*64, "3"*64)
        for op, vid in [("activate", "0.70.0-b44"), ("rollback", "0.70.0-b42")]:
            intent = j.Intent(identity, op, j.Metadata(B, A, None), vid,
                              "a"*64, "b"*64, "c"*64, "d"*64, 43)
            evidence = self.root / j.INTENT
            evidence.write_bytes(j.encode(intent))
            for index, state in enumerate(j.transitions(intent)):
                with self.subTest(op=op, index=index):
                    for name in ("current", "previous", "rejected"):
                        raw = getattr(state, name)
                        path = self.root / name
                        if raw is None:
                            path.unlink(missing_ok=True)
                        else:
                            path.write_bytes(raw)
                    self.denied(verify=lambda _: self.fail("unresolved intent"))
                    self.assertEqual(evidence.read_bytes(), j.encode(intent))


def _exit_before_ack(root, pipe):
    import os
    lab._receive(pipe)
    with lab._exclusive(root / "writer"):
        os._exit(17)
