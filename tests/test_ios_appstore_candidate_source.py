"""Portable source-contract audit only; no Xcode/native iOS execution."""
import plistlib
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios"
SOURCES = IOS / "CourtMobile" / "Sources"


def project_target():
    project = (IOS / "project.yml").read_text(encoding="utf-8")
    return project.split("  CourtMobileCommercial:", 1)[1].split("schemes:", 1)[0]


class AppStoreCandidateSourceTests(unittest.TestCase):
    def test_commercial_target_keeps_exact_code_boundary(self):
        target = project_target()
        paths = re.findall(r"^      - path: ([^\r\n]+)$", target, re.MULTILINE)
        self.assertEqual(set(paths), {
            "CourtMobile/Sources/CourtMobileApp.swift",
            "CourtMobile/Sources/CourtDesign.swift",
            "CourtMobile/Sources/PersonalMobileClient.swift",
            "CourtMobile/Sources/PersonalMobileViews.swift",
            "CourtMobile/Sources/Pickers.swift",
            "CourtMobile/Assets.xcassets",
            "CourtMobile/CommercialResources/PrivacyInfo.xcprivacy",
        })
        self.assertEqual(len(paths), 7)
        self.assertIn("COURTMON_PERSONAL_MOBILE", target)
        self.assertIn("ru.danchenko.courtmonitor.personal", target)
        self.assertIn('COURT_PERSONAL_ORIGIN: ""', target)
        self.assertIn("NSAllowsArbitraryLoads: false", target)
        for forbidden in ("NSBonjourServices", "UIBackgroundModes", "SKExternalPurchase",
                          "CODE_SIGN_ENTITLEMENTS", "Store.swift", "License.swift",
                          "PhoneMonitor.swift", "TelegramSetupView.swift"):
            self.assertNotIn(forbidden, target)
        entry = (SOURCES / "CourtMobileApp.swift").read_text(encoding="utf-8")
        commercial = entry.split("#if COURTMON_PERSONAL_MOBILE", 1)[1].split("#else", 1)[0]
        self.assertIn("PersonalMobileRoot()", commercial)
        self.assertNotIn("Store.shared", commercial)
        self.assertNotIn("PhoneMonitor.shared", commercial)

    def test_commercial_visible_sources_have_no_purchase_cta_or_links(self):
        entry = (SOURCES / "CourtMobileApp.swift").read_text(encoding="utf-8")
        active = entry.split("#if COURTMON_PERSONAL_MOBILE", 1)[1].split("#else", 1)[0]
        paths = ("CourtDesign.swift", "PersonalMobileClient.swift", "PersonalMobileViews.swift", "Pickers.swift")
        active += "\n".join((SOURCES / name).read_text(encoding="utf-8") for name in paths)
        for forbidden in ("import StoreKit", "ExternalPurchaseLink", "SKExternalPurchase",
                          "Link(destination:", "openURL(", "UIApplication.shared.open",
                          "checkout", "Оплатить", "Продлить", "Купить", "Оплатите"):
            self.assertNotIn(forbidden, active)
        self.assertIn("subscription_until", active)
        self.assertIn("access_until", active)
        self.assertIn("QRScannerView", active)

    def test_preliminary_reason_manifest_is_resource_only_for_commercial(self):
        project = (IOS / "project.yml").read_text(encoding="utf-8")
        target = project_target()
        self.assertIn("CourtMobile/CommercialResources/PrivacyInfo.xcprivacy\n        buildPhase: resources", target)
        self.assertNotIn("CommercialResources", project.split("  CourtMobileCommercial:", 1)[0])
        manifest = plistlib.loads((IOS / "CourtMobile" / "CommercialResources" / "PrivacyInfo.xcprivacy").read_bytes())
        self.assertEqual(manifest["NSPrivacyAccessedAPITypes"], [{
            "NSPrivacyAccessedAPIType": "NSPrivacyAccessedAPICategorySystemBootTime",
            "NSPrivacyAccessedAPITypeReasons": ["35F9.1"],
        }])
        # Do not silently claim that the backend/collection audit is complete.
        self.assertNotIn("NSPrivacyCollectedDataTypes", manifest)
        self.assertNotIn("NSPrivacyTrackingDomains", manifest)
        client = (SOURCES / "PersonalMobileClient.swift").read_text(encoding="utf-8")
        self.assertIn("let began=ProcessInfo.processInfo.systemUptime", client)
        self.assertIn("presentationSeconds(requestElapsed:ProcessInfo.processInfo.systemUptime-began)", client)

    def test_manual_validator_is_unsigned_commercial_only_and_sdk_gated(self):
        script = (IOS / "tools" / "validate_commercial_candidate.sh").read_text(encoding="utf-8")
        self.assertIn('[[ "$(uname -s)" != "Darwin" ]]', script)
        self.assertIn('xcodebuild -version', script)
        self.assertIn('xcrun --sdk iphoneos --show-sdk-version', script)
        self.assertEqual(script.count('BASH_REMATCH[1]}" -lt 26'), 2)
        self.assertIn("-scheme CourtMobileCommercial ", script)
        self.assertNotIn("-scheme CourtMobile -", script)
        self.assertIn("CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO", script)
        self.assertIn('COURT_PERSONAL_ORIGIN=""', script)
        self.assertIn('test -f "$app/PrivacyInfo.xcprivacy"', script)
        for forbidden in ("xcodebuild -exportArchive", "altool", "notarytool", "upload-app",
                          "gh release", "workflow_dispatch", "brew install", "-allowProvisioningUpdates"):
            self.assertNotIn(forbidden, script)

    def test_legacy_ci_is_not_proof_of_commercial_appstore_build(self):
        ci = (ROOT / ".github" / "workflows" / "ios.yml").read_text(encoding="utf-8")
        self.assertIn("-scheme CourtMobile -configuration Release", ci)
        self.assertNotIn("-scheme CourtMobileCommercial", ci)
        self.assertIn("CODE_SIGNING_ALLOWED=NO", ci)
        self.assertIn("CourtMobile.ipa", ci)
        # It remains a separate legacy validation path; do not treat as upload.


if __name__ == "__main__":
    unittest.main()
