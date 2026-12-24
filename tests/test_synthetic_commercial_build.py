"""Lightweight synthetic build-automation tests. No compiler, installer or network."""
import pathlib
import json
import subprocess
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

    def test_package_only_signer_command_omits_raw_exe(self):
        args = ("fixture-private.tmp","fixture-license-public.pem","internal.exe",
                "package.zip","0.69.3",65185,"manifest.json")
        legacy = b.sign_manifest_args(*args)
        self.assertIn("--exe",legacy)
        self.assertIn("--exe-url",legacy)
        self.assertNotIn("--package-only",legacy)
        package_only = b.sign_manifest_args(*args,package_only=True)
        self.assertIn("--package-only",package_only)
        self.assertNotIn("--exe",package_only)
        self.assertNotIn("--exe-url",package_only)
        self.assertNotIn("internal.exe",package_only)
        self.assertEqual(package_only[package_only.index("--package")+1],"package.zip")
        self.assertEqual(package_only[package_only.index("--manifest-url")+1],b.MANIFEST_URL)
        with self.assertRaises(ValueError):
            b.sign_manifest_args(*args,package_only=1)

    def test_compiled_exe_matches_signed_inner_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp)/"internal.exe"
            path.write_bytes(b"MZfixture")
            manifest = {"exe":path.name,"files":{path.name:[path.stat().st_size,b.sha_file(path)]}}
            b.verify_built_exe(path,manifest)
            with self.assertRaises(ValueError):
                b.verify_built_exe(path,{**manifest,"exe":"other.exe"})
            path.write_bytes(b"MZchanged")
            with self.assertRaises(ValueError):
                b.verify_built_exe(path,manifest)

    def test_explicit_compiler_package_only_flag_forwarded(self):
        argv = ["--source-root","source","--build-root","build",
                "--vcvars64","vcvars64.bat","--iscc","ISCC.exe",
                "--expected-commit","a"*40,"--compile","--build-number","65185"]
        for flag,expected in (([],False),(["--package-only"],True)):
            with patch.object(b,"preflight",return_value=({},{})), patch.object(b,"compile_only") as build:
                self.assertEqual(0,b.main(argv+flag))
                self.assertIs(build.call_args.kwargs["package_only"],expected)

    def test_read_only_default_does_not_compile(self):
        argv = ["--source-root", "source", "--build-root", "build",
                "--vcvars64", "vcvars64.bat", "--iscc", "ISCC.exe",
                "--expected-commit", "a" * 40]
        with patch.object(b, "preflight", return_value=({}, {})) as gate, \
             patch.object(b, "compile_only", side_effect=AssertionError) as build:
            self.assertEqual(0, b.main(argv))
            gate.assert_called_once()
            build.assert_not_called()


    def test_inventory_git_tree_matches_actual_git_mode_and_sort(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            fixtures = {"a.c": b"A", "a/z.bin": b"Z", "b.txt": b"B", "a0": b"Q"}
            for name, data in fixtures.items():
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            git = ["git", "-C", str(root)]
            subprocess.run(git + ["add", "."], check=True)
            subprocess.run(git + ["update-index", "--chmod=+x", "a/z.bin"], check=True)
            expected = subprocess.check_output(git + ["write-tree"]).decode().strip()
            entries = [(p, "100755" if p == "a/z.bin" else "100644", b.git_blob(v), len(v))
                       for p, v in fixtures.items()]
            self.assertEqual(expected, b.git_tree_sha(entries))
            self.assertNotEqual(expected, b.git_tree_sha([(p,"100644",sha,n) for p,mode,sha,n in entries]))

    def test_inventory_rejects_directory_alias_and_file_directory_conflict(self):
        sha = b.git_blob(b"x")
        for paths in (["A/x","a/y"],["a","a/x"],["a/x","a"],["a","A"],["a","a"],["x?"]):
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                b.git_tree_sha([(p,"100644",sha,1) for p in paths])

    def test_inventory_requires_external_trusted_tree_and_exact_schema(self):
        sha = b.git_blob(b"x")
        tree = b.git_tree_sha([("a","100644",sha,1)])
        commit = "a"*40
        value = {"commit":commit,"tree":tree,"files":[{"path":"a","mode":"100644","sha":sha,"size":1}]}
        with tempfile.TemporaryDirectory() as temp:
            p = pathlib.Path(temp)/"inventory.json"
            p.write_text(json.dumps(value))
            self.assertEqual({"a":(sha,1)}, b.read_inventory(p,commit,tree))
            for _, trusted in (("bad","b"*40),):
                with self.assertRaises(ValueError):
                    b.read_inventory(p,commit,trusted)
            for change in ({"mode":"100755"},{"mode":"120000"},{"sha":"b"*40},{"extra":1}):
                bad = {**value,"files":[{**value["files"][0],**change}]}
                p.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):
                    b.read_inventory(p,commit,tree)
            p.write_text('{"commit":"'+commit+'","commit":"'+commit+'","tree":"'+tree+'","files":[]}')
            with self.assertRaises(ValueError):
                b.read_inventory(p,commit,tree)

    def test_strict_export_inventory_extra_missing_size_and_exact_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root = pathlib.Path(temp)
            source = root/"export";source.mkdir()
            (source/"a").write_bytes(b"ok\r\n")
            tree = {"a":(b.git_blob(b"ok\n"),3)}
            b.strict_source_inventory(source,tree)
            dest=root/"snapshot"
            self.assertEqual(1,b.copy_verified_export(source,dest,tree))
            self.assertEqual(b"ok\n",(dest/"a").read_bytes())
            with self.assertRaises(ValueError):
                b.strict_source_inventory(source,{"a":(b.git_blob(b"ok\n"),4)})
            with self.assertRaises(ValueError):
                b.strict_source_inventory(source,{"a":(b.git_blob(b"bad"),3)})
            (source/"extra").mkdir()
            with self.assertRaises(ValueError):
                b.strict_source_inventory(source,tree)
            (source/"extra").rmdir()
            (source/"unexpected").write_bytes(b"x")
            with self.assertRaises(ValueError):
                b.strict_source_inventory(source,tree)
            (source/"unexpected").unlink()
            (source/"a").unlink()
            with self.assertRaises(ValueError):
                b.strict_source_inventory(source,tree)

    def test_inventory_reparse_simulation_refuses_before_copy(self):
        with tempfile.TemporaryDirectory() as temp:
            root=pathlib.Path(temp);source=root/"export";source.mkdir()
            p=source/"a";p.write_bytes(b"ok")
            tree={"a":(b.git_blob(b"ok"),2)}
            original=b._reparse
            with patch.object(b,"_reparse",side_effect=lambda path: path==p or original(path)):
                with self.assertRaises(ValueError):
                    b.copy_verified_export(source,root/"out",tree)
            self.assertFalse((root/"out").exists())

    def test_inventory_and_expected_tree_are_required_as_pair(self):
        with patch.object(b,"check_paths"):
            with self.assertRaises(ValueError):
                b.preflight(None,None,"a"*40,None,None,pathlib.Path("inventory.json"),None)
            with self.assertRaises(ValueError):
                b.preflight(None,None,"a"*40,None,None,None,"b"*40)


if __name__ == "__main__":
    unittest.main()
