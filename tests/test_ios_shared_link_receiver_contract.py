"""Portable actual Python wire/source contract checks, not Swift execution."""
import ast
import json
from pathlib import Path
import unittest
from courtmon.shared_link_view import canonical_link

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios"
CORE = IOS / "CourtCore/Sources/CourtCore"
FIXTURE = IOS / "CourtCore/Tests/CourtCoreTests/Fixtures/shared_link_v1.json"


def server_canonical():
    # Execute only the exact existing pure function; never load any key or
    # initialize the server or credentials.
    source = ROOT / "server/admincenter/keys.py"
    node = next(n for n in ast.parse(source.read_text()).body if isinstance(n, ast.FunctionDef) and n.name == "canonical")
    scope = {"json": json}
    exec(compile(ast.Module(body=[node], type_ignores=[]), str(source), "exec"), scope)
    return scope["canonical"]


class SharedLinkContract(unittest.TestCase):
    def test_exact_fixture_bytes_match_server_canonical_and_public_link_output(self):
        fixture = json.loads(FIXTURE.read_text())
        previous = None; staged = []; digests = set()
        canonical = server_canonical()
        for item in fixture["pages"]:
            self.assertEqual(item["cursor"], previous)
            raw = item["body"].encode("ascii")
            env = json.loads(raw)
            self.assertEqual(canonical(env), raw)
            self.assertEqual(set(env), {"reply_to", "result"})
            self.assertEqual(env["reply_to"], item["requestDigest"])
            self.assertNotIn(env["reply_to"], digests); digests.add(env["reply_to"])
            page = env["result"]
            self.assertEqual(set(page), {"complete", "links", "next", "offset", "revision", "snapshot", "total"})
            self.assertEqual(list(page), sorted(page))
            self.assertEqual(page["offset"], len(staged))
            self.assertEqual(page["revision"], fixture["revision"])
            self.assertLessEqual(len(raw), 512 * 1024)
            self.assertLessEqual(len(page["links"]), 2048)
            self.assertEqual([canonical_link(v) for v in page["links"]], page["links"])
            staged.extend(page["links"])
            self.assertEqual(page["complete"], len(staged) == page["total"])
            previous = page["next"]
        self.assertIsNone(previous)
        self.assertEqual(sorted(set(staged)), fixture["expectedLinks"])
        self.assertEqual(len(set(staged)), len(staged))

    def test_swift_source_dormant_and_exact_grammar_shape(self):
        source = (CORE / "SharedLinkPageReceiver.swift").read_text()
        for literal in ('static let pageItems = 2048', 'static let pageBytes = 512 * 1024',
                        'grant.role == 1', 'grant.expires - grant.issued <= 900',
                        'current() == expected', 'reply.requestCursor == cursor',
                        'requestDigests.insert(reply.requestDigest).inserted', 'page.replyTo == reply.requestDigest',
                        'page.offset == Int64(staged.count)', 'page.total <= page.revision',
                        'staged.insert(link).inserted', 'usedCursors.insert(successor).inserted',
                        'prior.revision == revision, prior.links != after', 'try gate()\n                return result',
                        'pattern.count <= bytes.count - index', 'guard index == bytes.count',
                        'before.subtracting(staged).sorted()'):
            self.assertIn(literal, source)
        for forbidden in ('URLSession', 'URLRequest', 'JSONSerialization', 'JSONDecoder', 'import CryptoKit', 'import SwiftUI',
                          'FileManager', 'UserDefaults', 'openURL(', 'StoreKit', 'checkout', 'https://enter.tochka.com'):
            self.assertNotIn(forbidden, source)
        # The dormant receiver is not wired to the existing ps1_ v3 pairing,
        # SwiftUI, actual login, or an unverified remote endpoint.
        for path in (IOS / 'CourtMobile/Sources').glob('*.swift'):
            self.assertNotIn('SharedLinkPageReceiver', path.read_text())
        client = (IOS / 'CourtMobile/Sources/PersonalMobileClient.swift').read_text()
        self.assertIn('PersonalReaderProtocol.request(for:pair)', client)
        self.assertNotIn('pm2_', client)

    def test_selected_calendar_source_still_read_only(self):
        reader = (CORE / "PersonalReader.swift").read_text()
        view = (IOS / "CourtMobile/Sources/PersonalMobileViews.swift").read_text()
        self.assertIn('case today, calendarWeek, nextSevenDays, thisMonth, upcoming', reader)
        self.assertIn('calendar.dateInterval(of:.month,for:day)', reader)
        self.assertIn('window(period:period,anchor:anchor ?? today)', reader)
        self.assertIn('case .nextSevenDays: end=calendar.date(byAdding:.day,value:7,to:today) ?? today', reader)
        self.assertIn('case .upcoming: end=nil', reader)
        self.assertIn('Месяц (МСК)', view)
        self.assertIn('Button("Сегодня") { anchor=nil }', view)
        self.assertIn('Прошедшая дата в снимке', view)
        self.assertIn('not a converted instant or a time to pass to a system calendar', reader)
        self.assertIn('Set(row.keys)==Set(["number","court_name","instance","next_hearing"])', reader)
        self.assertIn('url.path="/api/sync/snapshot"', reader)
        self.assertNotIn('checkout', view)
        self.assertNotIn('StoreKit', view)


if __name__ == '__main__': unittest.main()
