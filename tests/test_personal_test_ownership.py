"""Synthetic ownership fixtures; no directory or security descriptor is changed."""
from contextlib import contextmanager
import os
import re
import uuid
from dataclasses import replace
from pathlib import PureWindowsPath
import unittest
from unittest.mock import patch
from courtmon import personal_test_ownership as own, personal_test_scope as scope
from courtmon import personal_test_config as cfg

USER = "S-1-5-21-1-2-3-1001"
OTHER = "S-1-5-21-1-2-3-1002"
BASE = r"D:\Synthetic\LocalAppData"
ROOT = BASE + "\\" + scope.TEST_DIRECTORY


def fixture(path, **kw):
    evidence = own.DirectoryEvidence(
        "\\\\?\\" + str(path), 42, 17, own.DIRECTORY, 3, "NTFS",
        own.PERSISTENT_ACLS, USER, own.DACL_PROTECTED,
        (own.Ace(own.ALLOW, 0, 0x1f01ff, USER),
         own.Ace(own.ALLOW, 3, 0x1f01ff, own.SYSTEM_SID)))
    return replace(evidence, **kw)


class PersonalTestOwnershipTests(unittest.TestCase):
    def verify(self, replacements=None, target=ROOT):
        replacements = replacements or {}
        events, active = [], []
        @contextmanager
        def fake(path):
            label = str(path)
            events.append(("open", label))
            active.append(label)
            try:
                yield replacements.get(label, fixture(path))
            finally:
                self.assertEqual(active.pop(), label)
                events.append(("close", label))
        own._verify_existing_reserved_root(target, BASE, USER, open_directory=fake)
        opened = [x[1] for x in events if x[0] == "open"]
        closed = [x[1] for x in events if x[0] == "close"]
        self.assertEqual(closed, list(reversed(opened)))
        self.assertEqual(opened[-1], ROOT)
        # No handle or trust token handed out and all observed handles released.
        self.assertEqual(active, [])

    def test_exact_chain_accepts_only_observational_fixture(self):
        self.verify()
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
            with self.assertRaises(SystemExit):
                scope.assert_bootstrap_allowed()

    def test_current_user_probe_never_accepts_external_identity(self):
        with patch.object(scope, "_windows_localappdata", side_effect=AssertionError):
            with self.assertRaises(scope.PersonalTestScopeError):
                own.inspect_current_test_root()
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True), \
             patch.object(scope, "_windows_localappdata", return_value=BASE), \
             patch.object(scope, "_windows_user_sid", return_value=USER), \
             patch.object(own, "_verify_existing_reserved_root", return_value=None) as verify:
            self.assertIsNone(own.inspect_current_test_root())
        verify.assert_called_once_with(PureWindowsPath(ROOT), BASE, USER)

    def test_invalid_or_nonreserved_path_fails_before_open(self):
        def forbidden(*a):
            raise AssertionError("Unexpected native path access")
        for p in (r"\\server\share\CourtMonitor-personal-test",
                  r"\\?\D:\Synthetic\LocalAppData\CourtMonitor-personal-test",
                  r"D:\Synthetic\..\LocalAppData\CourtMonitor-personal-test",
                  r"D:\Synthetic\LocalAppData\CourtMonitor-personal-test.",
                  r"D:\Synthetic\LocalAppData\CourtMonitor-personal-test:stream",
                  r"D:\Synthetic\LocalAppData\CourtMonitor-personal-test-export",
                  r"D:\Synthetic\LocalAppData\courtmonitor-personal-test"):
            with self.subTest(path_kind=p.rsplit("\\", 1)[-1]), self.assertRaises(scope.PersonalTestScopeError):
                own._verify_existing_reserved_root(p, BASE, USER, open_directory=forbidden)

    def test_path_volume_and_reparse_mismatch_denied(self):
        ancestor = r"D:\Synthetic"
        for name, changes in {
            "alias": {"final_path": r"\\?\D:\Other"},
            "reparse": {"attributes": own.DIRECTORY | own.REPARSE},
            "file": {"attributes": 0},
            "remote_drive": {"drive_type": 4},
            "non_ntfs": {"filesystem": "FAT32"},
            "no_acl": {"filesystem_flags": 0},
            "volume_changed": {"volume_serial": 43},
            "missing_file_id": {"file_index": 0},
            "missing_volume_id": {"volume_serial": 0},
        }.items():
            with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                self.verify({ancestor: fixture(ancestor, **changes)})

    def test_root_acl_ownership_unknown_grants_refused(self):
        for name, changes in {
            "wrong_owner": {"owner_sid": OTHER},
            "unprotected": {"descriptor_control": 0},
            "null_acl": {"dacl": None},
            "empty_acl": {"dacl": ()},
            "foreign_read": {"dacl": fixture(ROOT).dacl + (own.Ace(own.ALLOW, 0, 1, OTHER),)},
            "foreign_inherited": {"dacl": fixture(ROOT).dacl + (own.Ace(own.ALLOW, own.INHERIT_ONLY, 1, OTHER),)},
            "unknown_ace": {"dacl": fixture(ROOT).dacl + (own.Ace(17, 0, 0, ""),)},
            "inherit_only_owner": {"dacl": (own.Ace(own.ALLOW, own.INHERIT_ONLY, 1, USER),)},
        }.items():
            with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                self.verify({ROOT: fixture(ROOT, **changes)})

    def test_handle_failure_cleans_preceding_handles(self):
        active = []
        @contextmanager
        def open_directory(path):
            if str(path) == ROOT:
                raise scope.PersonalTestScopeError("Missing synthetic root")
            active.append(path)
            try:
                yield fixture(path)
            finally:
                active.pop()
        with self.assertRaises(scope.PersonalTestScopeError):
            own._verify_existing_reserved_root(ROOT, BASE, USER, open_directory=open_directory)
        self.assertEqual(active, [])


class PersonalTestOwnershipNativeReadOnly(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and os.environ.get("COURTMON_OWNER_NATIVE_READONLY") == "1",
                         "explicit Windows read-only diagnostic only")
    def test_native_system_dir_metadata_and_missing_fixture(self):
        # System directory metadata only: no user/test profile contents, no
        # directory creation, no ACL change, no path or SID output.
        system = own._path(os.environ["SystemRoot"])
        with own._native_directory(system) as ev:
            canonical = own._canonical(ev.final_path)
            self.assertTrue(canonical.casefold() == own._path_key(system).casefold())
            own._check_path_evidence(own._path(canonical), ev)
            self.assertTrue(bool(ev.owner_sid) and ev.dacl is not None)
            with self.assertRaises(scope.PersonalTestScopeError):
                own._check_root_acl(ev, scope._windows_user_sid())
        missing = system / ("CourtMonitor-ownership-probe-" + uuid.uuid4().hex)
        with self.assertRaises(scope.PersonalTestScopeError):
            with own._native_directory(missing):
                self.fail("Unexpected synthetic path exists")


class PersonalTestOwnershipNativeFixture(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt" and bool(os.environ.get("COURTMON_OWNER_NATIVE_FIXTURE")),
                         "explicit Windows synthetic fixture only")
    def test_native_positive_protected_root_and_junction_refusal(self):
        # The isolated disposable fixture must already have been created by
        # an authorized user. This method only opens metadata handles.
        base = os.environ["COURTMON_OWNER_NATIVE_FIXTURE"]
        if not re.fullmatch(r"D:\\CourtMonitor-TEST-OwnershipFixture-[0-9a-f]{32}\\LocalAppData", base):
            self.fail("Synthetic fixture path is outside the permitted D: namespace")
        local = own._path(base)
        root = local / scope.TEST_DIRECTORY
        sid = scope._windows_user_sid()
        with own._native_directory(root) as ev:
            own._check_path_evidence(root, ev)
            own._check_root_acl(ev, sid)
        self.assertIsNone(own._verify_existing_reserved_root(root, local, sid))

        junction = local.parent / "JunctionBase"
        with own._native_directory(junction) as ev:
            self.assertTrue(bool(ev.attributes & own.REPARSE))
        with self.assertRaises(scope.PersonalTestScopeError):
            own._verify_existing_reserved_root(junction / scope.TEST_DIRECTORY, junction, sid)


if __name__ == "__main__":
    unittest.main()
