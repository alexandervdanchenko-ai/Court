"""Synthetic bundle trees only; no actual .app is opened or executed."""
from dataclasses import replace
import os
from pathlib import Path
import plistlib
import struct
import tempfile
import unittest

from courtmon.macos_bundle_layout import BundleMetadata, BundleLayoutError, validate_fixture_bundle


class BundleFixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="cm-bundle-layout-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve(strict=True)
        self.bundle = self.root / "CourtMonitor Synthetic.app"
        self.contents = self.bundle / "Contents"
        self.resources = self.contents / "Resources"
        self.frameworks = self.contents / "Frameworks"
        for p in (self.resources,self.frameworks,self.contents/"MacOS"):
            p.mkdir(parents=True)
        self.exe = self.contents/"MacOS"/"SyntheticLauncher"
        self.plist = self.contents/"Info.plist"
        self.metadata = BundleMetadata(self.bundle.name,"org.synthetic.courtmonitor",
                                       self.exe.name,"1.2.3","123","12.0",
                                       ("Contents/Resources/icon.dat",
                                        "Contents/Frameworks/QtFixture/Versions/Current/qt.dat"))
        (self.resources/"icon.dat").write_bytes(b"synthetic")
        fw = self.frameworks/"QtFixture"/"Versions"
        (fw/"A").mkdir(parents=True)
        (fw/"A"/"qt.dat").write_bytes(b"synthetic")
        (fw/"Current").symlink_to("A",target_is_directory=True)
        self.info = {"CFBundleIdentifier":self.metadata.identifier,
                     "CFBundleExecutable":self.metadata.executable,
                     "CFBundlePackageType":"APPL",
                     "CFBundleShortVersionString":self.metadata.short_version,
                     "CFBundleVersion":self.metadata.build_version,
                     "LSMinimumSystemVersion":self.metadata.minimum_os}
        self.write_plist()
        self.write_header()

    def write_plist(self, fmt=plistlib.FMT_XML):
        self.plist.write_bytes(plistlib.dumps(self.info,fmt=fmt))

    def write_header(self,cpu=0x0100000c,subtype=0,kind=2,ncmds=1,sizecmds=8):
        self.exe.write_bytes(struct.pack("<8I",0xfeedfacf,cpu,subtype,kind,ncmds,sizecmds,0,0)+b"\x00"*8)
        self.exe.chmod(0o700)

    def refuse(self, expected=None):
        with self.assertRaises(BundleLayoutError):
            validate_fixture_bundle(self.bundle,expected or self.metadata)

    def test_valid_fixture_xml(self):
        self.assertEqual(validate_fixture_bundle(self.bundle,self.metadata),
                         {"layout":"fixture-only","architecture":"arm64-header-only",
                          "metadata":"exact","resource_count":2,"startup_admitted":False})

    def test_valid_fixture_binary_plist(self):
        self.write_plist(plistlib.FMT_BINARY)
        self.assertFalse(validate_fixture_bundle(self.bundle,self.metadata)["startup_admitted"])

    def test_metadata_mismatch(self):
        for key in self.info:
            with self.subTest(key=key):
                original=self.info[key]
                self.info[key]="different"
                self.write_plist()
                self.refuse()
                self.info[key]=original
                self.write_plist()

    def test_duplicate_plist_key(self):
        data=self.plist.read_bytes()
        data=data.replace(b"</dict>",b"<key>CFBundleIdentifier</key><string>duplicate</string></dict>")
        self.plist.write_bytes(data)
        self.refuse()

    def test_unapproved_launch_integration(self):
        self.info["LSEnvironment"]={"SYNTHETIC":"value"}
        self.write_plist()
        self.refuse()

    def test_extra_metadata_requires_exact_review(self):
        self.info["CFBundleName"]="Synthetic"
        self.write_plist()
        self.refuse()
        expected=replace(self.metadata,extra_plist=(("CFBundleName","Synthetic"),))
        self.assertFalse(validate_fixture_bundle(self.bundle,expected)["startup_admitted"])
        self.refuse(replace(self.metadata,extra_plist=(("CFBundleName","Other"),)))

    def test_icon_metadata_requires_pinned_resource(self):
        self.info["CFBundleIconFile"]="icon.dat"
        self.write_plist()
        expected=replace(self.metadata,extra_plist=(("CFBundleIconFile","icon.dat"),))
        self.assertFalse(validate_fixture_bundle(self.bundle,expected)["startup_admitted"])
        self.refuse(replace(expected,required_resources=("Contents/Frameworks/QtFixture/Versions/Current/qt.dat",)))

    def test_wrong_architecture(self):
        self.write_header(cpu=0x01000007)
        self.refuse()

    def test_wrong_subtype(self):
        self.write_header(subtype=2)
        self.refuse()

    def test_wrong_macho_type(self):
        self.write_header(kind=6)
        self.refuse()

    def test_invalid_load_command_bounds(self):
        self.write_header(ncmds=2,sizecmds=8)
        self.refuse()

    def test_non_executable(self):
        self.exe.chmod(0o600)
        self.refuse()

    def test_empty_required_file(self):
        (self.resources / "icon.dat").write_bytes(b"")
        self.refuse()

    def test_empty_required_file_via_framework_link(self):
        (self.frameworks / "QtFixture/Versions/A/qt.dat").write_bytes(b"")
        self.refuse()

    def test_malformed_xml(self):
        data = self.plist.read_bytes()
        for variant in (data.split(b"</dict>")[0], data.replace(b"</dict>", b"</array>"),
                        data.replace(b'encoding="UTF-8"', b'encoding="invalid-fixture"')):
            with self.subTest(size=len(variant)):
                self.assertNotEqual(variant, data)
                self.plist.write_bytes(variant)
                self.refuse()

    def test_packager_must_supply_versions(self):
        for keys in (("CFBundleVersion",), ("LSMinimumSystemVersion",),
                     ("CFBundleVersion", "LSMinimumSystemVersion")):
            with self.subTest(keys=keys):
                info = {k: v for k, v in self.info.items() if k not in keys}
                self.plist.write_bytes(plistlib.dumps(info))
                self.refuse()

    def test_missing_resource(self):
        (self.resources/"icon.dat").unlink()
        self.refuse()

    def test_noncanonical_resource(self):
        self.refuse(replace(self.metadata,required_resources=("Contents/Resources/../Info.plist",)))

    def test_absolute_symlink(self):
        outside=self.root/"Outside"
        outside.write_bytes(b"synthetic")
        (self.resources/"escape").symlink_to(outside)
        self.refuse()

    def test_relative_symlink_escape(self):
        outside=self.root/"Outside"
        outside.write_bytes(b"synthetic")
        (self.resources/"escape").symlink_to("../../../Outside")
        self.refuse()

    def test_symlink_loop(self):
        (self.resources/"A").symlink_to("B")
        (self.resources/"B").symlink_to("A")
        self.refuse()

    def test_symlink_to_ancestor(self):
        (self.resources/"ancestor").symlink_to("..",target_is_directory=True)
        self.refuse()

    def test_symlink_to_launcher_resource_refused(self):
        (self.resources/"alias").symlink_to("../MacOS/SyntheticLauncher")
        self.refuse(replace(self.metadata,required_resources=("Contents/Resources/alias",)))

    def test_hardlink_refused(self):
        os.link(self.resources/"icon.dat",self.resources/"copy.dat")
        self.refuse()

    def test_case_collision_if_filesystem_allows(self):
        if (self.resources/"ICON.dat").exists():
            self.skipTest("case-insensitive fixture filesystem")
        (self.resources/"ICON.dat").write_bytes(b"synthetic")
        self.refuse()

    def test_extra_launcher_refused(self):
        (self.contents/"MacOS"/"Extra").write_bytes(b"synthetic")
        self.refuse()

    def test_fifo_refused(self):
        if not hasattr(os,"mkfifo"):
            self.skipTest("requires POSIX")
        os.mkfifo(self.resources/"pipe")
        self.refuse()

    def test_bundle_root_symlink_refused(self):
        target=self.root/"Moved.app"
        self.bundle.rename(target)
        self.bundle.symlink_to(target,target_is_directory=True)
        self.refuse()


if __name__ == "__main__":
    unittest.main()
