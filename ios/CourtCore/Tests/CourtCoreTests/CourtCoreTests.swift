import XCTest
@testable import CourtCore

final class CourtCoreTests: XCTestCase {
    func fixture(_ name: String) throws -> Data {
        let url = Bundle.module.url(forResource: "Fixtures/" + name, withExtension: nil)
            ?? Bundle.module.resourceURL!.appendingPathComponent("Fixtures").appendingPathComponent(name)
        return try Data(contentsOf: url)
    }

    func key() throws -> SyncKey {
        try SyncKey(pairCode: String(decoding: try fixture("pair.txt"), as: UTF8.self))
    }

    func testPairCode() throws {
        let k = try key()
        XCTAssertEqual(k.raw, Data(0..<32))
        XCTAssertThrowsError(try SyncKey(pairCode: "courtmon://pair?k=abc"))
    }

    func testSnapshotFromPython() throws {
        let snap = try decodeSnapshot(try fixture("snapshot.bin"), key: try key())
        XCTAssertEqual(snap.cases.count, 1)
        let c = snap.cases[0]
        XCTAssertEqual(c.shortNumber, "02-4855/2026")
        XCTAssertEqual(c.rid, 81)
        XCTAssertEqual(c.court, "Бутырский районный суд")
        XCTAssertEqual(c.writ?.state, "delayed")
        XCTAssertEqual(c.plan?.first?.text, "Подготовить возражения")
        XCTAssertEqual(c.deadlines?.first?.done, false)
        XCTAssertNotNil(c.hearingDate)
        XCTAssertEqual(snap.peers?["ios0001"], 120)
        XCTAssertTrue(c.brief?.contains("Суть") ?? false)
    }

    func testJournalLines() throws {
        let k = try key()
        let line = String(decoding: try fixture("journal.txt"), as: UTF8.self)
        let e = try k.readJournalLine(line)
        XCTAssertEqual(e["t"] as? String, "cases")
        XCTAssertEqual((e["v"] as? [String: Any])?["notes"] as? String, "Примечание")
        let own = try k.journalLine(["t": "hearing_plan", "g": "p1", "ts": 7, "n": "ios1", "v": ["done": 1]])
        let back = try k.readJournalLine(own)
        XCTAssertEqual(back["g"] as? String, "p1")
    }

    func testJournalWriterAppends() throws {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let w = JournalWriter(node: "ios1", key: try key(), folder: dir)
        let s1 = try w.append([w.update("cases", gid: "c1", values: ["notes": "a"])])
        let s2 = try w.append([w.delete("hearing_plan", gid: "p1")])
        XCTAssertGreaterThan(s2, s1)
        let lines = try String(contentsOf: w.file).split(separator: "\n")
        XCTAssertEqual(lines.count, 2)
        XCTAssertEqual(try w.key.readJournalLine(String(lines[1]))["d"] as? Int, 1)
    }

    func testDates() {
        XCTAssertNotNil(DateParse.any("05.10.2026 10:40"))
        XCTAssertNotNil(DateParse.any("2026-10-05"))
        XCTAssertNil(DateParse.any(""))
        XCTAssertTrue(DateParse.hasKnownTime("05.10.2026 10:40"))
        XCTAssertTrue(DateParse.hasKnownTime("2026-10-05 00:00"))
        XCTAssertFalse(DateParse.hasKnownTime("2026-10-05"))
        XCTAssertFalse(DateParse.hasKnownTime("05.10.2026"))
        XCTAssertFalse(DateParse.hasKnownTime("2026-10-05 25:61"))
        XCTAssertFalse(DateParse.hasKnownTime(nil))
    }
}

final class MonitorTests: XCTestCase {
    func page(_ name: String) throws -> String {
        let url = Bundle.module.url(forResource: "Fixtures/" + name, withExtension: nil)
            ?? Bundle.module.resourceURL!.appendingPathComponent("Fixtures").appendingPathComponent(name)
        return SitePage.decode(try Data(contentsOf: url), contentType: nil)
    }

    func testMosgorsudRows() throws {
        let rows = SitePage.rows(try page("mos_civil.html"))
        XCTAssertGreaterThan(rows.count, 20)
        XCTAssertTrue(rows.contains { $0.text.contains("Вынесено решение") })
        XCTAssertTrue(rows.contains { $0.text.contains("Судебное заседание") && $0.date != nil })
    }

    func testSudrfWindows1251AndHearing() throws {
        let rows = SitePage.rows(try page("sudrf_card.html"))
        XCTAssertEqual(rows.count, 2)
        let h = SitePage.nextHearing(rows)
        XCTAssertNotNil(h)
        XCTAssertTrue(h!.1.contains("Судебное заседание"))
        XCTAssertTrue(h!.1.contains("зал 5"))
    }

    func testDiff() throws {
        let rows = SitePage.rows(try page("sudrf_card.html"))
        var w = CaseWatch()
        XCTAssertTrue(diffRows(rows, watch: &w, known: []).isEmpty)       // первая проверка — только запоминаем
        let extra = SiteRow(cells: ["Вынесено определение", "02.10.2026"], key: "new", date: nil)
        XCTAssertEqual(diffRows(rows + [extra], watch: &w, known: []).count, 1)
        XCTAssertTrue(diffRows(rows + [extra], watch: &w, known: []).isEmpty)
        let known = SiteRow(cells: ["Судебное заседание", "03.10.2026"], key: "k2", date: nil)
        XCTAssertTrue(diffRows([known], watch: &w, known: [("03.10.2026", "Судебное заседание")]).isEmpty)
    }

    func testPairInfo() throws {
        let p = try PairInfo("courtmon://pair?k=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8&g=abc123&t=github_pat_x%2Fy")
        XCTAssertEqual(p.gist, "abc123")
        XCTAssertEqual(p.token, "github_pat_x/y")
        XCTAssertNil(try PairInfo("courtmon://pair?k=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8").gist)
    }
}
