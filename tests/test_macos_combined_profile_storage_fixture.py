"""Privately proposed native Mac combined-interface test. Not application admission."""
from __future__ import annotations

import hashlib
import io
import os
import pathlib
import platform
import stat
import sys
import tempfile
import types
import unittest

PROFILE = ("9c987d3b6b0882210343af3e0d8fb0919c968124", "55ad1f4b0aa2dc99a1ae033eef7fe75443b39c4ccaee6437e76bb180ec2f3fba", 5635)
STORAGE = ("19275e6be8c5bf2630a9fdceb9ae1f63d2636306", "e65c9bbdca580deb60612b992fbb4d899b38d7ce9feff55ec95f24340051f159", 3369)
PLANNER_SOURCE = "def _plan_macos_app_dir(*, platform, architecture, home, commercial_build, args):\n    \"\"\"Pure candidate only. No launch, profile access or directory creation.\"\"\"\n    if type(args) is not tuple or args or type(commercial_build) is not bool:\n        raise ProfilePathError(\"Invalid macOS profile request\")\n    from .macos_profile_contract import ProfileContractError, plan_profile\n    try:\n        return plan_profile(\n            platform=platform, architecture=architecture, home=home,\n            edition=\"commercial\" if commercial_build else \"personal\",\n        ).application_support\n    except ProfileContractError as exc:\n        raise ProfilePathError(\"Invalid macOS profile\") from exc\n"
FIXTURE_HOME = pathlib.PurePosixPath("/Users/FixtureHome")


class ProfilePathError(OSError):
    """Fixture shim for the exact planner's expected exception base."""


def checked_bytes(path, pin):
    if path.is_symlink() or not path.is_file():
        raise ValueError("fixture source required")
    data = path.read_bytes()
    blob = hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()
    if (blob, hashlib.sha256(data).hexdigest(), len(data)) != pin:
        raise ValueError("source pin mismatch")
    return data


def load_pinned(name, path, pin):
    data = checked_bytes(path, pin)
    module = types.ModuleType(name)
    module.__package__ = "courtmon"
    sys.modules[name] = module
    exec(compile(data, name, "exec"), module.__dict__)
    return module


def load_planner():
    namespace = {"__package__": "courtmon", "ProfilePathError": ProfilePathError}
    exec(compile(PLANNER_SOURCE, "<exact pure planner fixture>", "exec"), namespace)
    return namespace["_plan_macos_app_dir"]


def relative_parts(plan, commercial):
    result = plan(platform="darwin", architecture="arm64", home=str(FIXTURE_HOME),
                  commercial_build=commercial, args=())
    # Pure lexical operation only. Never resolve/open the synthetic absolute home.
    parts = result.relative_to(FIXTURE_HOME).parts
    expected = ("Library", "Application Support",
                "CourtMonitor-commercial" if commercial else "CourtMonitor-personal")
    if parts != expected:
        raise AssertionError("unexpected planned tuple")
    return parts


def private_dir(parent_fd, name):
    os.mkdir(name, 0o700, dir_fd=parent_fd)
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)


class CombinedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cm-profile-combined-", dir=RUNNER_TEMP)
        self.addCleanup(self.temp.cleanup)
        self.anchor = os.open(self.temp.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, self.anchor)
        root = os.fstat(self.anchor)
        self.assertEqual(root.st_uid, os.getuid())
        self.assertEqual(stat.S_IMODE(root.st_mode), 0o700)
        self.personal = relative_parts(PLAN, False)
        self.commercial = relative_parts(PLAN, True)
        self.library = private_dir(self.anchor, self.personal[0])
        self.addCleanup(os.close, self.library)
        self.support = private_dir(self.library, self.personal[1])
        self.addCleanup(os.close, self.support)

    def test_planned_editions_compose_with_native_descriptor_evidence(self):
        p = private_dir(self.support, self.personal[-1])
        self.addCleanup(os.close, p)
        c = private_dir(self.support, self.commercial[-1])
        self.addCleanup(os.close, c)
        with STORAGE_MODULE.observe_private_dir(self.anchor, self.personal) as a:
            with STORAGE_MODULE.observe_private_dir(self.anchor, self.commercial) as b:
                observed = [os.fstat(a), os.fstat(b)]
                for identity, original in zip(observed, (p, c), strict=True):
                    self.assertEqual((identity.st_dev, identity.st_ino),
                                     (os.fstat(original).st_dev, os.fstat(original).st_ino))
                    self.assertEqual(identity.st_uid, os.getuid())
                    self.assertEqual(stat.S_IMODE(identity.st_mode), 0o700)
                self.assertEqual(observed[0].st_dev, observed[1].st_dev)
                self.assertNotEqual(observed[0].st_ino, observed[1].st_ino)

    def test_absent_selected_edition_is_not_created(self):
        p = private_dir(self.support, self.personal[-1])
        self.addCleanup(os.close, p)
        with STORAGE_MODULE.observe_private_dir(self.anchor, self.personal):
            pass
        before = set(os.listdir(self.support))
        with self.assertRaises(STORAGE_MODULE.StorageEvidenceError):
            with STORAGE_MODULE.observe_private_dir(self.anchor, self.commercial):
                self.fail("absent edition unexpectedly observed")
        self.assertEqual(set(os.listdir(self.support)), before)
        self.assertNotIn(self.commercial[-1], before)

    def test_invalid_planner_request_never_reaches_observer(self):
        observations = []
        def select_then_observe(**kwargs):
            plan = PLAN(**kwargs)
            observations.append(plan)
            # No native observation is attempted for invalid requests.
            raise AssertionError("invalid input reached observer")
        good = dict(platform="darwin", architecture="arm64", home=str(FIXTURE_HOME),
                    commercial_build=True, args=())
        for updates in (dict(args=("invalid",)), dict(commercial_build=1),
                        dict(platform="linux"), dict(architecture="x86_64"),
                        dict(home="/Users/Shared")):
            with self.subTest(updates=updates):
                with self.assertRaises(ProfilePathError):
                    select_then_observe(**(good | updates))
        self.assertEqual(observations, [])
        self.assertEqual(os.listdir(self.support), [])


def main():
    global RUNNER_TEMP, PLAN, STORAGE_MODULE
    if len(sys.argv) != 3 or sys.platform != "darwin" or platform.machine() != "arm64":
        raise SystemExit("HOLD: native arm64 macOS and two exact fixture sources required")
    if not os.getuid() or os.getuid() != os.geteuid():
        raise SystemExit("HOLD: unprivileged equal UID required")
    # Standard hosted isolated runner temp. No user home or product root.
    if os.environ.get("GITHUB_ACTIONS") != "true" or not os.environ.get("RUNNER_TEMP"):
        raise SystemExit("HOLD: hosted disposable fixture required")
    RUNNER_TEMP = pathlib.Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    # Only the two explicitly supplied, independently approved input files.
    package = types.ModuleType("courtmon")
    package.__path__ = []
    sys.modules["courtmon"] = package
    load_pinned("courtmon.macos_profile_contract", pathlib.Path(sys.argv[1]), PROFILE)
    STORAGE_MODULE = load_pinned("courtmon.macos_storage_evidence", pathlib.Path(sys.argv[2]), STORAGE)
    PLAN = load_planner()
    result = unittest.TextTestRunner(verbosity=1, stream=io.StringIO()).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(CombinedTests))
    if not result.wasSuccessful() or result.testsRun != 3 or result.skipped:
        raise SystemExit("HOLD: expected three exact synthetic tests")
    print("PASS combined native synthetic 3/3 only; ACL and actual startup HOLD; NO ADMISSION OR RELEASE")


if __name__ == "__main__":
    main()
