"""Fixture-only tests of exact PyInstaller metadata integration contract."""
import ast
import importlib.util
import pathlib
import shutil
import subprocess
import sys
import plistlib
import struct
import tempfile
import unittest

from courtmon import macos_bundle_layout as layout
fixture_spec=importlib.util.spec_from_file_location("qt_fixture_layout",
    pathlib.Path(__file__).resolve().parent/"macos_qt_smoke"/"qt_fixture_layout.py")
assert fixture_spec is not None and fixture_spec.loader is not None
fixture=importlib.util.module_from_spec(fixture_spec)
fixture_spec.loader.exec_module(fixture)


class QtFixtureIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="cm-qt-packaging-")
        self.addCleanup(self.temp.cleanup)
        self.root=pathlib.Path(self.temp.name).resolve(strict=True)
        self.bundle=self.root/"dist"/fixture.BUNDLE_NAME
        self.contents=self.bundle/"Contents"
        self.launcher=self.contents/"MacOS"/fixture.EXECUTABLE
        self.launcher.parent.mkdir(parents=True)
        self.launcher.write_bytes(struct.pack("<8I",0xfeedfacf,0x0100000c,0,2,1,8,0,0)+b"\x00"*8)
        self.launcher.chmod(0o700)
        for name in fixture.REQUIRED_RESOURCES:
            path=self.bundle/name
            if ".framework/" in name:
                version=path.parent/"Versions"/"A"
                version.mkdir(parents=True)
                (version/path.name).write_bytes(b"synthetic framework")
                (version.parent/"Current").symlink_to("A",target_is_directory=True)
                path.symlink_to("Versions/Current/"+path.name)
            else:
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(b"synthetic resource")
        self.info={"CFBundleIdentifier":fixture.BUNDLE_IDENTIFIER,
                   "CFBundleExecutable":fixture.EXECUTABLE,
                   "CFBundlePackageType":"APPL",
                   "CFBundleShortVersionString":fixture.SHORT_VERSION,
                   "CFBundleVersion":fixture.BUILD_VERSION,
                   "LSMinimumSystemVersion":fixture.MINIMUM_OS,
                   **dict(fixture.EXTRA_PLIST)}
        self.plist=self.contents/"Info.plist"
        self.write()

    def write(self):
        self.plist.write_bytes(plistlib.dumps(self.info))

    def test_exact_spec_and_validator_metadata_agree(self):
        spec=pathlib.Path(fixture.__file__).with_name("qt-layout-smoke.spec")
        tree=ast.parse(spec.read_text())
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call)
               and isinstance(n.func,ast.Name) and n.func.id=="BUNDLE"]
        self.assertEqual(len(calls),1)
        kw={x.arg:ast.literal_eval(x.value) for x in calls[0].keywords}
        self.assertEqual(kw["name"],fixture.BUNDLE_NAME)
        self.assertEqual(kw["bundle_identifier"],fixture.BUNDLE_IDENTIFIER)
        self.assertEqual(kw["version"],fixture.SHORT_VERSION)
        self.assertEqual(kw["info_plist"],{"CFBundleVersion":fixture.BUILD_VERSION,
                                         "LSMinimumSystemVersion":fixture.MINIMUM_OS})
        self.assertFalse(fixture.evidence(layout,self.root)["startup_admitted"])

    def test_exact_validator_staging_cli(self):
        harness=self.root/"qt_fixture_layout.py"
        validator=self.root/"macos_bundle_layout.py"
        shutil.copyfile(fixture.__file__,harness)
        shutil.copyfile(layout.__file__,validator)
        cmd=[sys.executable,"-I","-B",str(harness),str(self.root)]
        result=subprocess.run(cmd,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0)
        self.assertIn("STARTUP_NOT_ADMITTED",result.stdout)
        validator.write_bytes(b"synthetic invalid validator")
        denied=subprocess.run(cmd,capture_output=True,text=True,timeout=10)
        self.assertNotEqual(denied.returncode,0)
        self.assertIn("exact reviewed layout validator absent",denied.stderr)

    def test_missing_explicit_versions_refused(self):
        for key in ("CFBundleVersion","LSMinimumSystemVersion"):
            with self.subTest(key=key):
                saved=self.info.pop(key)
                self.write()
                with self.assertRaises(layout.BundleLayoutError):
                    fixture.evidence(layout,self.root)
                self.info[key]=saved

    def test_absent_offscreen_refused(self):
        (self.bundle/fixture.REQUIRED_RESOURCES[2]).unlink()
        with self.assertRaises(layout.BundleLayoutError):
            fixture.evidence(layout,self.root)

    def test_empty_cocoa_refused(self):
        (self.bundle/fixture.REQUIRED_RESOURCES[1]).write_bytes(b"")
        with self.assertRaises(layout.BundleLayoutError):
            fixture.evidence(layout,self.root)

    def test_unknown_identifier_refused(self):
        self.info["CFBundleIdentifier"]="org.synthetic.other"
        self.write()
        with self.assertRaises(layout.BundleLayoutError):
            fixture.evidence(layout,self.root)

    def test_extra_metadata_refused(self):
        self.info["CFBundleSignature"]="TEST"
        self.write()
        with self.assertRaises(layout.BundleLayoutError):
            fixture.evidence(layout,self.root)


if __name__=="__main__":
    unittest.main()
