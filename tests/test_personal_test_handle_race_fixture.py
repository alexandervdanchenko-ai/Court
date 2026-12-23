"""Optional native diagnostic: an observed directory is not later write authority.

Only a fresh empty fixture on D: is created. No production/TEST profile, ACL
change, registry, installer, executable or actual file is touched.
"""
import os
from pathlib import Path
import re
import stat
import unittest
import uuid

from courtmon import personal_test_ownership as own


@unittest.skipUnless(os.name == "nt" and os.environ.get("COURTMON_OWNER_RACE_FIXTURE") == "1",
                     "explicit Windows synthetic handle-race diagnostic only")
class PersonalTestHandleRaceFixture(unittest.TestCase):
    def assert_fixture_path(self, root, path):
        self.assertRegex(root.name, r"^CourtMonitor-TEST-HandleRaceFixture-[0-9a-f]{32}$")
        self.assertEqual(root.parent, Path("D:\\"))
        self.assertTrue(path == root or root in path.parents)
        if path.exists():
            self.assertFalse(getattr(path.lstat(),"st_file_attributes",0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
            self.assertEqual(path.resolve(strict=True), path)
        else:
            self.assertEqual(path.parent.resolve(strict=True), path.parent)

    def try_rename_while_owned(self, root, source, destination):
        self.assert_fixture_path(root, source)
        self.assert_fixture_path(root, destination)
        self.assertFalse(destination.exists())
        try:
            source.rename(destination)
        except OSError as ex:
            self.assertIn(ex.winerror, (5, 32), "rename failed for unrelated reason")
            self.assertTrue(source.is_dir())
            self.assertFalse(destination.exists())
            return False
        self.assertFalse(source.exists())
        self.assertTrue(destination.is_dir())
        return True

    def assert_replacement_identity(self, path, original):
        with own._native_directory(own._path(str(path))) as replacement:
            own._check_path_evidence(own._path(str(path)), replacement)
            self.assertEqual(replacement.final_path, original.final_path)
            self.assertEqual(replacement.volume_serial, original.volume_serial)
            self.assertNotEqual(replacement.file_index, original.file_index,
                                "observed path alone cannot authorize later mutation")

    def test_metadata_handles_never_establish_later_path_identity(self):
        root = Path("D:\\") / ("CourtMonitor-TEST-HandleRaceFixture-" + uuid.uuid4().hex)
        base = root / "LocalAppData"
        moved_base = root / "MovedLocalAppData"
        child = base / "CourtMonitor-personal-test"
        backup = base / "PriorFixtureChild"
        root.mkdir(exist_ok=False)
        try:
            self.assert_fixture_path(root, root)
            base.mkdir()
            child.mkdir()
            with own._native_directory(own._path(str(base))) as parent:
                own._check_path_evidence(own._path(str(base)), parent)
                with own._native_directory(own._path(str(child))) as original:
                    own._check_path_evidence(own._path(str(child)), original)
                    child_renamed = self.try_rename_while_owned(root, child, backup)
                    if child_renamed:
                        # Some Windows metadata-only handles permit rename
                        # despite FILE_SHARE_DELETE being absent.
                        child.mkdir()
                        self.assert_replacement_identity(child, original)
                        self.assert_fixture_path(root, child)
                        child.rmdir()
                        self.assert_fixture_path(root, backup)
                        backup.rename(child)
                    with own._native_directory(own._path(str(child))) as still:
                        self.assertEqual((still.volume_serial,still.file_index),
                                         (original.volume_serial,original.file_index))
                    parent_renamed = self.try_rename_while_owned(root, base, moved_base)
                    if parent_renamed:
                        base.mkdir()
                        child.mkdir()
                        self.assert_replacement_identity(base, parent)
                        self.assert_replacement_identity(child, original)
                        self.assert_fixture_path(root, child)
                        child.rmdir()
                        self.assert_fixture_path(root, base)
                        base.rmdir()
                        self.assert_fixture_path(root, moved_base)
                        moved_base.rename(base)
                    print("Metadata handle rename permitted: child=%s parent=%s" %
                          (child_renamed, parent_renamed))
            # After both handles close, ordinary path-based operations could
            # successfully replace the directory. Test only our empty fixture.
            self.assert_fixture_path(root, child)
            self.assert_fixture_path(root, backup)
            child.rename(backup)
            child.mkdir()
            self.assert_replacement_identity(child, original)
        finally:
            # Nonrecursive cleanup of exact known, empty ordinary directories.
            # If a rename escaped the barrier, include only its known paths.
            for path in (child, backup, moved_base/"CourtMonitor-personal-test",
                         moved_base/"PriorFixtureChild", base, moved_base, root):
                if path.exists():
                    self.assert_fixture_path(root, path)
                    self.assertTrue(path.is_dir() and not any(path.iterdir()))
                    path.rmdir()
            self.assertFalse(root.exists())


if __name__ == "__main__":
    unittest.main()

