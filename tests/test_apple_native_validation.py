"""Portable source and synthetic unsigned bundle checks; never run Xcode or CI."""
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch
from tools.packaging import check_apple_unsigned_bundle as check

ROOT=Path(__file__).resolve().parents[1]
WORKFLOW=ROOT/".github/workflows/apple-native-validation.yml"

class Workflow(unittest.TestCase):
    def setUp(self):self.text=WORKFLOW.read_text(encoding="utf-8")
    def test_only_manual_event_and_read_only_token(self):
        events=self.text.split('"on":\n',1)[1].split("\npermissions:",1)[0]
        self.assertIn("  workflow_dispatch:\n",events)
        self.assertEqual([x.strip() for x in events.splitlines() if x.startswith("  ") and not x.startswith("   ")],["workflow_dispatch:"])
        self.assertIn("permissions:\n  contents: read\n",self.text)
        self.assertIn("github.event_name == 'workflow_dispatch' && inputs.confirm_unsigned_validation",self.text)
        self.assertIn("default: false",events)
        self.assertIn("timeout-minutes: 30",self.text)
    def test_no_upload_signing_or_automatic_release(self):
        for forbidden in ("gh release", "gh issue", "upload-artifact", "contents: write", "issues: write",
                          "secrets.", "-allowProvisioningUpdates", "notarytool", "codesign ", "xcodebuild archive", "-exportArchive", "brew install", "sudo ", "xtool dev"):
            self.assertNotIn(forbidden,self.text)
        self.assertEqual(self.text.count("uses:"),1)
        self.assertIn("actions/checkout@11d5960a326750d5838078e36cf38b85af677262",self.text)
        self.assertIn("persist-credentials: false",self.text)
        self.assertIn('test "$(git rev-parse HEAD)" = "$EXPECTED_SHA"',self.text)
    def test_version_pins_and_both_builds(self):
        for exact in ("runs-on: macos-26", "Xcode_26.5.app/Contents/Developer", "Build version 17F42", "iphoneos --show-sdk-version)\" = 26.5",
                      "macosx --show-sdk-version)\" = 26.5", "cut -d. -f1)\" = 26", "Xcode 26.5", "XcodeGen/releases/download/2.44.1/xcodegen.zip", "a2e905fb68446e9bb4008cdfe2e13e3f176d0cbcca828b71770f8e53fca91b73",
                      "shasum -a 256 -c -", "swift test --package-path ios/CourtCore", "for scheme in CourtMobile CourtMobileCommercial",
                      "CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO", 'COURT_PERSONAL_ORIGIN=""', "check_apple_unsigned_bundle.py", "xcrun lipo -archs"):
            self.assertIn(exact,self.text)
        self.assertLess(self.text.index("shasum -a 256 -c -"),self.text.index("ditto -x -k"))
    def test_project_identity_and_sources(self):
        p=ROOT/"ios/project.yml";text=p.read_text(encoding="utf-8")
        for scheme,bundle in check.IDENTITIES.items():
            self.assertIn(f"  {scheme}:\n",text);self.assertIn(f"PRODUCT_BUNDLE_IDENTIFIER: {bundle}\n",text)
        self.assertIn('iOS: "16.0"',text)
        self.assertIn('COURT_PERSONAL_ORIGIN: ""',text)
        self.assertIn('CODE_SIGNING_ALLOWED: "NO"',text)
        self.assertIn("NSAllowsArbitraryLoads: false",text)
        for line in text.splitlines():
            if line.strip().startswith("- path: CourtMobile/"):
                self.assertTrue((ROOT/"ios"/line.split(":",1)[1].strip()).exists(),line)
        core=(ROOT/"ios/CourtCore/Package.swift").read_text(encoding="utf-8")
        self.assertIn(".macOS(.v13)",core);self.assertIn(".iOS(.v16)",core)
        self.assertIn(".testTarget(name: \"CourtCoreTests\"",core)

class Bundle(unittest.TestCase):
    def make(self,scheme):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        app=Path(t.name)/(scheme+".app");app.mkdir();(app/scheme).write_bytes(b"synthetic executable")
        data=dict(CFBundleIdentifier=check.IDENTITIES[scheme],CFBundleExecutable=scheme,CFBundlePackageType="APPL",
                  CFBundleSupportedPlatforms=["iPhoneOS"],MinimumOSVersion="16.0",CourtPersonalOrigin="",
                  NSAppTransportSecurity={"NSAllowsArbitraryLoads":False})
        self.write(app,data);return app,data
    def write(self,app,data):
        (app/"Info.plist").write_bytes(plistlib.dumps(data))
    def test_both_fixture_bundles(self):
        for scheme in check.IDENTITIES:
            with self.subTest(scheme=scheme):
                app,_=self.make(scheme);self.assertTrue(check.check(scheme,app))
    def test_wrong_identity_or_platform(self):
        for k,v in (("CFBundleIdentifier","other"),("CFBundleExecutable","other"),("CFBundlePackageType","FMWK"),
                    ("CFBundleSupportedPlatforms",["MacOSX"]),("MinimumOSVersion","17.0")):
            with self.subTest(k=k):
                app,d=self.make("CourtMobile");d[k]=v;self.write(app,d)
                with self.assertRaises(check.BundleRefused):check.check("CourtMobile",app)
    def test_signed_material_refused(self):
        for name in ("embedded.mobileprovision","_CodeSignature"):
            app,_=self.make("CourtMobile");(app/name).write_bytes(b"fixture")
            with self.assertRaises(check.BundleRefused):check.check("CourtMobile",app)
    def test_commercial_origin_or_ats_refused(self):
        for k,v in (("CourtPersonalOrigin","https://sample.invalid"),("NSAppTransportSecurity",{"NSAllowsArbitraryLoads":True}),
                    ("NSAppTransportSecurity",{"NSAllowsArbitraryLoads":0})):
            app,d=self.make("CourtMobileCommercial");d[k]=v;self.write(app,d)
            with self.assertRaises(check.BundleRefused):check.check("CourtMobileCommercial",app)
    def test_missing_or_malformed_file_rejected(self):
        app,_=self.make("CourtMobile");(app/"Info.plist").write_bytes(b"invalid")
        self.assertEqual(check.main(["check","CourtMobile",str(app)]),2)
        (app/"CourtMobile").unlink()
        self.assertEqual(check.main(["check","CourtMobile",str(app)]),2)
    def test_unknown_scheme_and_wrong_path_refused(self):
        app,_=self.make("CourtMobile")
        self.assertEqual(check.main(["check","unknown",str(app)]),2)
        self.assertEqual(check.main(["check","CourtMobileCommercial",str(app)]),2)

if __name__=="__main__":unittest.main()
