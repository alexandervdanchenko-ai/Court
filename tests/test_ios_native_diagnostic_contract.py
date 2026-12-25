"""Static source/manifest checks only. No Swift, Xcode or dependency resolution."""
import json
from pathlib import Path
import plistlib
import unittest

ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT/'ios'

class NativeDiagnosticContract(unittest.TestCase):
    def test_standalone_manifest_declares_verified_dependency_minimum_without_language_upgrade(self):
        manifest=(IOS/'CourtPublicMonitor/Package.swift').read_text()
        self.assertTrue(manifest.startswith('// swift-tools-version:6.0\n'))
        self.assertIn('swiftLanguageModes: [.v5]',manifest)
        self.assertNotIn('swiftLanguageModes: [.v6]',manifest)
        self.assertIn('platforms:[.iOS(.v16),.macOS(.v13)]',manifest)
        self.assertIn('.package(path:"../CourtCore")',manifest)
        self.assertIn('.package(url:"https://github.com/scinfu/SwiftSoup.git",revision:"55eb40465437a832f1d1c8b633fae1ee4adac5f4")',manifest)
        self.assertIn('.testTarget(name:"CourtPublicMonitorTests",dependencies:["CourtPublicMonitor"])',manifest)
        self.assertNotIn('CourtLocalRegistryUI',manifest)
        source=(IOS/'CourtPublicMonitor/Sources/CourtPublicMonitor')
        self.assertTrue((source/'MosgorsudPublicParser.swift').is_file())
        self.assertTrue((source/'SudrfPublicFixtureAdapter.swift').is_file())
        tests=(IOS/'CourtPublicMonitor/Tests/CourtPublicMonitorTests')
        for name in ('LocalRegistryStateTests.swift','PublicManualMonitorTests.swift','SudrfPublicFixtureTests.swift'):
            self.assertIn('@testable import CourtPublicMonitor',(tests/name).read_text())

    def test_core_fixture_resources_remain_in_existing_package(self):
        core=(IOS/'CourtCore/Package.swift').read_text()
        self.assertTrue(core.startswith('// swift-tools-version:5.9\n'))
        self.assertIn('.target(name: "CourtCore")',core)
        self.assertIn('.testTarget(name: "CourtCoreTests", dependencies: ["CourtCore"], resources: [.copy("Fixtures")])',core)
        self.assertNotIn('SwiftSoup',core);self.assertNotIn('CourtPublicMonitor',core)
        tests=IOS/'CourtCore/Tests/CourtCoreTests'
        for name in ('personal_v3.json','shared_link_v1.json'):
            self.assertTrue((tests/'Fixtures'/name).is_file())
        for name,fixture in [('PersonalReaderTests.swift','personal_v3'),('SharedLinkPageReceiverTests.swift','shared_link_v1')]:
            text=(tests/name).read_text()
            self.assertIn('@testable import CourtCore',text)
            self.assertIn('Bundle.module.url(forResource:',text)
            self.assertIn(f'"{fixture}"',text)
            self.assertIn('subdirectory:',text)
            self.assertIn('"Fixtures"',text)

    def test_existing_app_and_xtool_boundaries_unchanged_in_static_contract(self):
        project=(IOS/'project.yml').read_text()
        personal,commercial=project.split('  CourtMobileCommercial:',1)
        commercial=commercial.split('schemes:',1)[0]
        self.assertIn('PRODUCT_BUNDLE_IDENTIFIER: ru.danchenko.courtmonitor\n',personal)
        self.assertIn('PRODUCT_BUNDLE_IDENTIFIER: ru.danchenko.courtmonitor.personal\n',commercial)
        self.assertIn('COURT_PERSONAL_ORIGIN: ""',commercial)
        self.assertIn('NSAllowsArbitraryLoads: false',commercial)
        self.assertIn('COURTMON_PERSONAL_MOBILE',commercial)
        self.assertIn('CODE_SIGNING_ALLOWED: "NO"',commercial)
        self.assertNotIn('NSBonjourServices',commercial)
        self.assertNotIn('UIBackgroundModes',commercial)
        for text in (personal,commercial):
            self.assertNotIn('CourtPublicMonitor',text);self.assertNotIn('SwiftSoup',text)
        for line in commercial.splitlines():
            if line.strip().startswith('- path: CourtMobile/'):
                self.assertTrue((IOS/line.split(':',1)[1].strip()).exists(),line)
        xtool=(IOS/'Package.swift').read_text(); config=(IOS/'xtool.yml').read_text()
        self.assertTrue(xtool.startswith('// swift-tools-version:5.9\n'))
        self.assertIn('bundleID: ru.danchenko.courtmonitor\n',config)
        self.assertIn('product: CourtMobile\n',config)
        self.assertNotIn('COURTMON_PERSONAL_MOBILE',xtool)
        self.assertNotIn('CourtPublicMonitor',xtool)
        info=plistlib.loads((IOS/'CourtMobile/xtool-Info.plist').read_bytes())
        self.assertTrue(info['NSAppTransportSecurity']['NSAllowsArbitraryLoads']) # legacy only
        asset=json.loads((IOS/'CourtMobile/Assets.xcassets/AppIcon.appiconset/Contents.json').read_text())
        self.assertEqual(asset['images'][0]['filename'],'icon-1024.png')
        self.assertIn('iconPath: CourtMobile/Assets.xcassets/AppIcon.appiconset/icon-1024.png',config)

    def test_manual_workflow_remains_unsigned_read_only_and_excludes_new_resolution(self):
        workflow=(ROOT/'.github/workflows/apple-native-validation.yml').read_text()
        self.assertIn('workflow_dispatch:',workflow)
        self.assertIn('contents: read',workflow)
        self.assertIn('swift test --package-path ios/CourtCore',workflow)
        self.assertIn('for scheme in CourtMobile CourtMobileCommercial',workflow)
        self.assertIn('COURT_PERSONAL_ORIGIN=""',workflow)
        self.assertIn('CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO',workflow)
        self.assertNotIn('CourtPublicMonitor',workflow)
        self.assertNotIn('SwiftSoup',workflow)
        self.assertNotIn('upload-artifact',workflow)
        self.assertNotIn('secrets.',workflow)

if __name__=='__main__': unittest.main()
