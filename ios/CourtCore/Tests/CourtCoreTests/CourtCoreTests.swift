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
    }
}
