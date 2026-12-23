"""Portable KAD manual-preview source contracts; no browser, Swift or network."""
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT/"ios"
PKG=IOS/"CourtPublicMonitor"
SRC=PKG/"Sources/CourtPublicMonitor/KadManualFixtureAdapter.swift"

class IOSKADManualFixtureContracts(unittest.TestCase):
    def test_explicit_origin_number_and_strict_url(self):
        source=SRC.read_text(encoding="utf-8")
        for marker in ('PublicCaseLink.canonical(raw)','parts.host=="kad.arbitr.ru"',
                       'parts.path.hasPrefix("/Card/")','PublicCaseLink.validRef(caseRef)','guard uid==nil',
                       'guard explicitUserAction','canonical(actual)==selection.url',
                       'candidates==Set([selection.number])','actual committed main-frame URL'):
            self.assertIn(marker,source)
        for forbidden in ("URLSession","URLRequest","WKWebView","evaluateJavaScript","FileManager","UserDefaults"):
            self.assertNotIn(forbidden,source)

    def test_visible_challenge_and_never_complete_header_preview(self):
        source=SRC.read_text(encoding="utf-8")
        for marker in ('.b-pravocaptcha-modal_wrapper,#captcha,.b-checking','input[type=password]',
                       'node.hasAttr("hidden")','node.hasClass("g-hidden")','aria-hidden','display:none|visibility:hidden',
                       '.b-case-header,#b-case-header','.js-case-header-case_num',
                       '#chrono_list_content .b-chrono-item-header','b-chrono-item-header--vks',
                       '.instantion-name','h2.b-case-result a','.b-instanceAdditional',
                       'Следующее заседание:', 'seen.insert(id).inserted',
                       'parsed.hasKnownTime ? PersonalAgenda.timeText(parsed.date) : nil',
                       'status:.partial,preview:KadManualPreview','visibleChronologyRows'):
            self.assertIn(marker,source)
        self.assertNotIn("status:.verified",source)
        self.assertNotIn("PublicObservation(",source)
        self.assertNotIn("CalendarEvent",source)
        self.assertIn("KadManualPreview(redacted)",source)

    def test_not_activated_in_current_monitor_ui_or_store(self):
        for name in ("PublicManualMonitor.swift","LocalRegistryState.swift"):
            self.assertNotIn("KadManualFixtureAdapter",(PKG/"Sources/CourtPublicMonitor"/name).read_text(encoding="utf-8"))
        self.assertNotIn("KadManualFixtureAdapter",(PKG/"Sources/CourtLocalRegistryUI/LocalRegistryView.swift").read_text(encoding="utf-8"))
        test=(PKG/"Tests/CourtPublicMonitorTests/KadManualFixtureTests.swift").read_text(encoding="utf-8")
        for marker in ("testHeaderOnlyPartialAndMissingTime","testExplicitGestureAndExactPublicCaseIdentity",
                       "testChallengeVisiblePasswordAndHiddenChallenge","testMalformedAndAmbiguousDOMRejectsPreview",
                       "testAutonomousMonitorNeverRequestsKAD","Unexpected network"):
            self.assertIn(marker,test)

if __name__=="__main__":
    unittest.main()
