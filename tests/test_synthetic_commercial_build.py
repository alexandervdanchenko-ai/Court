"""Lightweight synthetic build-automation tests. No compiler, installer or network."""
import pathlib
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from tools.packaging import synthetic_commercial_build as b


class SyntheticCommercialBuildTests(unittest.TestCase):
    def test_exact_blob_normalizes_only_if_hash_matches(self):
        raw = b"one\nTWO\n"
        self.assertEqual(raw, b.normalized_blob(raw.replace(b"\n", b"\r\n"), b.git_blob(raw)))
        self.assertEqual(raw, b.normalized_blob(raw, b.git_blob(raw)))
        with self.assertRaises(ValueError):
            b.normalized_blob(b"wrong", b.git_blob(raw))

    def test_windows_unsafe_archive_paths(self):
        for name in ("../x", "/x", "a\\b", "C:x", "a//b", "a/./b", "a/../b", "NUL.txt",
                     "a/COM1", "a/trailing.", "a/trailing ", "a/\x00b", "a/\nfile"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                b.safe_name(name)
        self.assertEqual("courtmon/a.py", b.safe_name("courtmon/a.py").as_posix())

    def test_tree_rejects_case_collisions_and_nonregular_objects(self):
        data = b"example"
        sha = b.git_blob(data).encode()
        record = b"100644 blob " + sha + b" 7\tFolder/a.txt\0"
        self.assertEqual({"Folder/a.txt": (sha.decode(), 7)}, b.parse_tree(record))
        for bad in (record + record.replace(b"Folder/a.txt", b"folder/A.txt"),
                    record.replace(b"100644", b"120000"),
                    record.replace(b"blob", b"tree"), record.replace(b"Folder/a.txt", b"../x")):
            with self.assertRaises(ValueError):
                b.parse_tree(bad)

    def test_archive_snapshot_exact_new_path(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            archive = root / "source.zip"
            tree = {"courtmon/a.py": (b.git_blob(b"abc\n"), 4)}
            with zipfile.ZipFile(archive, "w") as z:
                z.writestr("courtmon/", b"")
                z.writestr("courtmon/a.py", b"abc\r\n")
            dest = root / "snapshot"
            self.assertEqual(1, b.export_snapshot(archive, dest, tree))
            self.assertEqual(b"abc\n", (dest / "courtmon/a.py").read_bytes())
            with self.assertRaises(ValueError):
                b.export_snapshot(archive, dest, tree)

    def test_archive_rejects_extra_missing_wrong_hash_and_traversal(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp); tree = {"a": (b.git_blob(b"ok"), 2)}
            for i, contents in enumerate(({"a": b"bad"}, {"a": b"ok", "extra": b"x"},
                                         {"../escape": b"x"}, {})):
                archive = root / f"{i}.zip"
                with zipfile.ZipFile(archive, "w") as z:
                    for p, data in contents.items():
                        z.writestr(p, data)
                with self.assertRaises(ValueError):
                    b.export_snapshot(archive, root / f"out{i}", tree)
            self.assertFalse((root / "escape").exists())

    def test_compiler_environment_does_not_inherit_profile_or_pythonpath(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            env = b.isolated_env(root, {"LOCALAPPDATA": "stable", "USERPROFILE": "stable",
                                       "PYTHONPATH": "foreign", "PYTHONHOME": "foreign"})
            self.assertEqual(str(root / "LOCALAPPDATA"), env["LOCALAPPDATA"])
            self.assertEqual(str(root / "USERPROFILE"), env["USERPROFILE"])
            self.assertNotIn("PYTHONPATH", env)
            self.assertNotIn("PYTHONHOME", env)
            self.assertEqual("1", env["PIP_NO_INDEX"])

    def test_compiled_config_must_bind_literals_to_exact_names(self):
        lp, up = b"test license public", b"test update public"
        lines = [
            f"SERVER_PUBLIC_KEY_PEM = {lp!r}",
            f"UPDATE_PUBLIC_KEY_PEM = {up!r}",
            f"DEFAULT_SERVER = {b.SERVER!r}",
            f"UPDATE_MANIFEST_URL = {b.MANIFEST_URL!r}",
            "COMMERCIAL_BUILD = True", "PERSONAL_MOBILE_EXPERIMENT = False", "BUILD = 65178",
        ]
        source = "\n".join(lines)
        b.verify_constants(compile(source, "synthetic", "exec"), lp, up, 65178)
        for changed in (source.replace("COMMERCIAL_BUILD = True", "COMMERCIAL_BUILD = False"),
                        source.replace("UPDATE_PUBLIC_KEY_PEM", "OTHER_PUBLIC_KEY"),
                        source.replace("BUILD = 65178", "BUILD = True"),
                        source.replace(b.SERVER, "https://live.example.com"),
                        source + "\nEXTRA = b'PRIVATE KEY-----'",
                        source + "\nprint('must not execute')"):
            with self.subTest(changed=changed[-40:]), self.assertRaises(ValueError):
                b.verify_constants(compile(changed, "synthetic", "exec"), lp, up, 65178)

    def test_command_flags_and_filename_are_compile_only(self):
        args = b.pyinstaller_args("0.69.3-b65178")
        self.assertIn("--noupx", args)
        self.assertIn("--onedir", args)
        self.assertIn("assets/app_commercial.ico", args)
        inn = b.inno_args(pathlib.Path("ISCC.exe"), "0.69.3", "0.69.3-b65178", "a" * 40)
        self.assertIn("/DCommercialBuild=1", inn)
        self.assertIn("/FCourtMonitorCommercialSetup-synthetic-aaaaaaaa", inn)
        self.assertTrue(any("MyTrustedManifest" in a for a in inn))
        self.assertEqual("installer\\CourtMonitor.iss", inn[-1])

    def test_read_only_default_does_not_compile(self):
        argv = ["--source-root", "source", "--build-root", "build",
                "--vcvars64", "vcvars64.bat", "--iscc", "ISCC.exe",
                "--expected-commit", "a" * 40]
        with patch.object(b, "preflight", return_value=({}, {})) as gate, \
             patch.object(b, "compile_only", side_effect=AssertionError) as build:
            self.assertEqual(0, b.main(argv))
            gate.assert_called_once()
            build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
