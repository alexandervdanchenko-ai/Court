"""Portable source contracts, native Swift XCTest pending Mac."""
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios"
CORE = IOS / "CourtPublicCore/Sources/CourtPublicCore/PublicCaseLink.swift"

class PublicLinkContracts(unittest.TestCase):
    def test_exact_supported_hosts_and_paths(self):
        source=CORE.read_text(encoding="utf-8")
        for marker in ('case "kad.arbitr.ru":','"/Card/"+uuid',
                       'case "mos-gorsud.ru","www.mos-gorsud.ru":','/services/cases/',
                       'case "vsrf.ru","www.vsrf.ru":','/lk/practice/claims/',
                       'host.hasSuffix(".sudrf.ru")','path=="/modules.php"',
                       'values["name"]=="sud_delo"','values["name_op"]=="case"',
                       '["case_id","case_uid","_uid"]','!privateHosts.contains($0)',
                       'raw[..<boundary.lowerBound].lowercased()=="https"'):
            self.assertIn(marker,source)
        for marker in ("URLSession","URLRequest","UserDefaults","FileManager","openURL","UIApplication"):
            self.assertNotIn(marker,source)

    def test_manual_search_context_is_never_returned(self):
        source=CORE.read_text(encoding="utf-8")
        manual=source.split("public static func fromManualPaste",1)[1].split("public struct PublicCaseLinkRegistry",1)[0]
        self.assertIn('value.lowercased().hasPrefix("http://")',manual)
        self.assertIn('value="https://"+String(value.dropFirst(7))',manual)
        self.assertIn("let safe=canonical(String(value[..<queryAt]))",manual)
        self.assertIn('mosSearchKeys:Set<String> = ["participant","courtAlias","caseNumber","back"]',source)
        self.assertIn("seen.insert(String(parts[0])).inserted",manual)
        self.assertIn("return safe",manual)
        self.assertNotIn("return value",manual)
        self.assertNotIn("removingPercentEncoding",manual)

    def test_registry_is_explicit_in_memory_and_no_case_limit(self):
        source=CORE.read_text(encoding="utf-8")
        registry=source.split("public struct PublicCaseLinkRegistry",1)[1]
        self.assertIn("public private(set) var links:[String]=[]",registry)
        self.assertIn("public mutating func importManual",registry)
        self.assertIn("text.utf8.count<=4*1024*1024",registry)
        self.assertIn("PublicCaseLink.fromManualPaste(String(line))",registry)
        self.assertIn("known.insert(safe).inserted",registry)
        self.assertIn("additions.append(safe)",registry)
        self.assertIn("links.append(contentsOf:preview.additions)",registry)
        self.assertNotIn("links.count<",registry)
        self.assertIn("public mutating func remove",registry)
        target=(IOS / "CourtMobile/Sources/PersonalMobileViews.swift").read_text(encoding="utf-8")
        self.assertNotIn("PublicCaseLinkRegistry",target)
        native=(IOS / "CourtCore/Tests/CourtCoreTests/PublicCaseLinkTests.swift").read_text(encoding="utf-8")
        self.assertIn("testOfficialCardAllowlist",native)
        self.assertIn("testExplicitPasteAndDeduplication",native)

if __name__ == "__main__":
    unittest.main()
