"""Stage5 isolated synthetic fixture tests; no actual user profile is opened."""
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from courtmon.macos_storage_evidence import observe_private_dir, StorageEvidenceError


@unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "non-root POSIX fixture only")
class PrivateFixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cm-stage5-fixture-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve(strict=True)
        self.anchor = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, self.anchor)

    def private(self, *parts):
        path = self.root.joinpath(*parts)
        path.mkdir(mode=0o700, parents=False)
        return path

    def refuse(self, *parts):
        with self.assertRaises(StorageEvidenceError):
            with observe_private_dir(self.anchor, parts):
                self.fail("unexpectedly observed directory")

    def test_existing_private_directory(self):
        p = self.private("CourtMonitor-personal")
        before = p.stat()
        with observe_private_dir(self.anchor, ("CourtMonitor-personal",)) as fd:
            self.assertEqual(os.fstat(fd).st_ino, before.st_ino)
            self.assertEqual(os.fstat(fd).st_dev, before.st_dev)
        self.assertEqual(list(p.iterdir()), [])
        self.assertEqual(p.stat().st_mode, before.st_mode)

    def test_nested_directory(self):
        self.private("Application Support")
        p = self.private("Application Support", "CourtMonitor-commercial")
        with observe_private_dir(self.anchor, ("Application Support","CourtMonitor-commercial")) as fd:
            self.assertEqual(os.fstat(fd).st_ino, p.stat().st_ino)

    def test_missing_no_creation(self):
        self.refuse("Missing")
        self.assertFalse((self.root / "Missing").exists())

    def test_symlink_refused(self):
        self.private("Target")
        (self.root / "Alias").symlink_to("Target", target_is_directory=True)
        self.refuse("Alias")

    def test_symlink_intermediate_refused(self):
        self.private("Target")
        self.private("Target","Child")
        (self.root / "Alias").symlink_to("Target", target_is_directory=True)
        self.refuse("Alias","Child")

    def test_file_refused(self):
        (self.root / "File").write_bytes(b"synthetic")
        self.refuse("File")

    def test_mode_refused(self):
        p = self.private("Shared")
        p.chmod(0o755)
        self.refuse("Shared")

    def test_wrong_owner_refused(self):
        self.private("Target")
        class WrongOwner:
            st_mode = stat.S_IFDIR | 0o700
            st_uid = os.getuid() + 1
        with patch("courtmon.macos_storage_evidence.os.stat", return_value=WrongOwner()):
            # support membership check must still use the original function.
            with patch("courtmon.macos_storage_evidence.os.supports_dir_fd",
                       os.supports_dir_fd | {os.stat}):
                self.refuse("Target")

    def test_case_alias_refused(self):
        self.private("Target")
        self.refuse("target")
        # On case-insensitive APFS, the alternative spelling may resolve to
        # the same inode. The observer still rejects it by exact listing.
        alias = self.root / "target"
        if alias.exists():
            self.assertEqual(alias.stat().st_ino, (self.root / "Target").stat().st_ino)

    def test_invalid_component_refused(self):
        for p in ("..", ".", "", "/Target", "A/B", "A\\B", "A\n", "A ", "é"):
            with self.subTest(component=p):
                self.refuse(p)

    def test_existing_symlink_realpath_changes(self):
        target = self.private("Target")
        link = self.root / "Alias"
        link.symlink_to("Target", target_is_directory=True)
        self.assertNotEqual(link, link.resolve(strict=True))
        self.assertEqual(link.resolve(strict=True), target)
        self.refuse("Alias")

    @unittest.skipUnless(sys.platform == "darwin" and platform.machine() == "arm64", "Darwin arm64 probe only")
    def test_native_apfs_acl_unknown_and_present(self):
        # Compile and run only this unrelated disposable test helper; no paths
        # are given to it, only the opened fixture directory descriptor.
        src = Path(__file__).resolve().parents[1] / "tests" / "macos_storage_probe.c"
        binary = self.root / "probe"
        subprocess.run(["/usr/bin/clang","-Wall","-Wextra","-Werror","-o",str(binary),str(src)],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, timeout=30)
        p = self.private("Native")
        with observe_private_dir(self.anchor, ("Native",)) as fd:
            def probe():
                return subprocess.run([str(binary),str(fd)], pass_fds=(fd,), capture_output=True,
                                      text=True, timeout=10)
            before = probe()
            self.assertEqual((before.returncode, before.stdout.strip()), (4,"APFS_PRIVATE_ACL_UNKNOWN_HOLD"))
            subprocess.run(["/bin/chmod","+a","everyone allow list",str(p)], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            after = probe()
            self.assertEqual((after.returncode, after.stdout.strip()), (3,"APFS_PRIVATE_ACL_PRESENT_REFUSED"))
            subprocess.run(["/bin/chmod","-N",str(p)], check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10)
            again = probe()
            self.assertEqual((again.returncode, again.stdout.strip()), (4,"APFS_PRIVATE_ACL_UNKNOWN_HOLD"))


if __name__ == "__main__":
    unittest.main()
