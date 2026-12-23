"""Portable monitor-source contract; SwiftSoup/Swift/URLSession not run on Windows."""
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT / "ios"
PKG=IOS / "CourtPublicMonitor"
SRC=PKG / "Sources/CourtPublicMonitor"

def read(name):
    return (SRC / name).read_text(encoding="utf-8")

class IndependentIOSMonitorSourceTests(unittest.TestCase):
    def test_isolated_dependency_pinned_and_no_target_activation(self):
        manifest=(PKG / "Package.swift").read_text(encoding="utf-8")
        self.assertIn('revision:"55eb40465437a832f1d1c8b633fae1ee4adac5f4"',manifest)
        self.assertIn('path:"../CourtCore"',manifest)
        self.assertNotIn("CourtPublicMonitor",(IOS / "project.yml").read_text(encoding="utf-8"))
        self.assertNotIn("PublicManualMonitor",(IOS / "CourtMobile/Sources/PersonalMobileViews.swift").read_text(encoding="utf-8"))

    def test_explicit_opt_in_identity_proposal_and_previous_result(self):
        source=read("PublicManualMonitor.swift")
        self.assertIn("guard enabled,let canonical=canonical",source)
        self.assertIn("if let expected=expected,expected.url != canonical",source)
        self.assertIn("if expected==nil",source)
        self.assertIn("status:.needsConfirmation,proposal:fresh,lastGood:nil",source)
        self.assertIn("lastGood:old",source)
        self.assertIn("old.hearings.allSatisfy",source)
        self.assertIn("old.status.isEmpty || !fresh.status.isEmpty",source)
        self.assertIn("guard !busy,nextAllowed.map",source)
        self.assertIn("status == .manualRequired ? 60 : 15",source)
        self.assertIn("Task.checkCancellation()",source)
        for forbidden in ("BGTaskScheduler","NotificationCenter","Store.shared","PhoneMonitor.shared","UserDefaults","Authorization"):
            self.assertNotIn(forbidden,source)

    def test_strict_network_and_redirect_limit(self):
        source=read("PublicManualMonitor.swift")
        for marker in ("URLSessionConfiguration.ephemeral","urlCache=nil","httpCookieStorage=nil",
                       "httpShouldSetCookies=false","urlCredentialStorage=nil",
                       "timeoutIntervalForRequest=8","timeoutIntervalForResource=25",
                       "completionHandler(nil)",".cancelAuthenticationChallenge",
                       "http.url==url","body.count<MosgorsudPublicParser.maxHTML",
                       "session.invalidateAndCancel()","target.host != requestURL.host",
                       "MosgorsudPublicParser.canonical(target.absoluteString)==canonical",
                       "!(300...399).contains(response.status)"):
            self.assertIn(marker,source)
        self.assertNotIn("URLSession.shared",source)
        self.assertEqual(source.count("await transport("),2)

    def test_fixed_dom_selectors_actual_roles_not_inferred(self):
        source=read("MosgorsudPublicParser.swift")
        for marker in ("PublicCaseLink.canonical(raw)",'["mos-gorsud.ru","www.mos-gorsud.ru"]',
                       "SwiftSoup.parse(html)",'.select(".card-sud")','cards.count==1',
                       'ul.breadcrumb li',"numbers.count==1","number(prior.number)==actualNumber",
                       'prior.uid.map({ $0==actualUid })',"SmartCaptcha","manualRequired",
                       'li.tablist__panel','судебные заседания не назначены','Результат рассмотрения',
                       "foundHearingTable || explicitEmpty",
                       'return "preliminary"','return "conversation"','return "unknown"'):
            self.assertIn(marker,source)
        self.assertNotIn("public let plaintiffs",source)
        self.assertNotIn("public let defendants",source)
        self.assertNotIn("URLSession",source)

    def test_native_fixture_tests_exist_no_network_invocation(self):
        source=(PKG / "Tests/CourtPublicMonitorTests/PublicManualMonitorTests.swift").read_text(encoding="utf-8")
        for marker in ("testExplicitConsentAndIdentityProposalThenVerified",
                       "testChallengePartialWrongIdentityAndHTTPErrorPreservePrevious",
                       "testNoRequestWithoutOptInNoUnsupportedOriginAndCooldown",
                       "testRedirectOnlySameCardWwwAliasAndNoOtherOrigin",
                       "testCancelledTransportDoesNotCreateObservation",
                       "transport:mock", "transport:forbidden"):
            self.assertIn(marker,source)
        self.assertNotIn("PublicDirectTransport.get(",source)

if __name__=="__main__":
    unittest.main()
