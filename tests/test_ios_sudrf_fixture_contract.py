"""Cross-platform SUDRF fixture source contracts; SwiftSoup/Swift not run."""
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT/"ios"
PKG=IOS/"CourtPublicMonitor"
SRC=PKG/"Sources/CourtPublicMonitor/SudrfPublicFixtureAdapter.swift"

class SudrfIOSFixtureContracts(unittest.TestCase):
    def test_exact_source_url_and_explicit_zone(self):
        source=SRC.read_text(encoding="utf-8")
        for marker in ('PublicCaseLink.canonical(raw)','host.hasSuffix(".sudrf.ru")',
                       'parts.path=="/modules.php"','host.hasSuffix(".mo.sudrf.ru")',
                       'host.hasSuffix("--mo.sudrf.ru")','host=="2kas.sudrf.ru"',
                       'response.finalURL.absoluteString==safe','!(300...399).contains(response.status)',
                       'expected.instance==actualInstance','expected.courtZone==zone','seenUid != urlUid'):
            self.assertIn(marker,source)
        self.assertNotIn("URLSession",source)
        self.assertNotIn("PublicDirectTransport.get",source)

    def test_verified_dom_and_real_event_values_only(self):
        source=SRC.read_text(encoding="utf-8")
        for marker in ("SwiftSoup.parse(html)",'input[name=captcha]','.mobile-lawcase',
                       '#case_window','#content','.case-num','.casenumber',
                       '.heading_title','.name-instanse','li[id^=tab_id_]','div[id^=tab_content_]',
                       'case "windows-1251","cp1251": return .windowsCP1251','encodings.count<=1',
                       'row.parents().array().first','foundTable || explicitEmpty',
                       'return "preliminary"','return "conversation"','return "unknown"',
                       'time:parsed.hasKnownTime ? PersonalAgenda.timeText(parsed.date) : nil'):
            self.assertIn(marker,source)
        self.assertNotIn("public let plaintiffs",source)
        self.assertNotIn("public let defendants",source)

    def test_failure_retention_and_no_live_dispatch(self):
        source=SRC.read_text(encoding="utf-8")
        self.assertIn("lastGood:old",source)
        self.assertIn("status:.needsConfirmation,proposal:facts,lastGood:nil",source)
        self.assertIn("old.events.allSatisfy",source)
        self.assertIn("[401,403,429].contains(response.status)",source)
        monitor=(PKG/"Sources/CourtPublicMonitor/PublicManualMonitor.swift").read_text(encoding="utf-8")
        ui=(PKG/"Sources/CourtLocalRegistryUI/LocalRegistryView.swift").read_text(encoding="utf-8")
        self.assertNotIn("SudrfPublicFixtureAdapter",monitor)
        self.assertNotIn("SudrfPublicFixtureAdapter",ui)
        native=(PKG/"Tests/CourtPublicMonitorTests/SudrfPublicFixtureTests.swift").read_text(encoding="utf-8")
        for marker in ("testClassicCP1251ModernUTF8AndExplicitIdentity","testWrongIdentityCaptchaPartialAndRedirectKeepLastGood",
                       "testKnownZoneAndExactPublicURLsOnly",'.windowsCP1251','31.02.2026'):
            self.assertIn(marker,native)
        self.assertNotIn("URLSession",native)

if __name__=="__main__":
    unittest.main()
