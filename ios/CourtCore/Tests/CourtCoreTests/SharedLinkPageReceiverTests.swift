import Foundation
import XCTest
@testable import CourtCore

final class SharedLinkPageReceiverTests: XCTestCase {
    typealias R = SharedLinkPageReceiver
    private let grant = R.Admission(accountScope: String(repeating: "a", count: 64), role: 1,
                                    sessionDigest: String(repeating: "b", count: 64),
                                    deviceDigest: String(repeating: "c", count: 64),
                                    generation: String(repeating: "d", count: 64),
                                    issued: 100, expires: 800, consent: true)
    private struct Fixture: Decodable {
        struct Reply: Decodable { let cursor: String?; let requestDigest: String; let body: String }
        let pages: [Reply]; let expectedLinks: [String]; let revision: Int64
    }
    private func fixture() throws -> Fixture {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "shared_link_v1", withExtension: "json", subdirectory: "Fixtures"))
        return try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
    }
    private func reply(_ f: Fixture.Reply, grant: R.Admission? = nil, body: String? = nil,
                       digest: String? = nil) throws -> R.VerifiedReply {
        try R.VerifiedReply(admission: grant ?? self.grant, requestCursor: f.cursor,
                            requestDigest: digest ?? f.requestDigest, body: Data((body ?? f.body).utf8))
    }
    private func read(_ replies: [R.VerifiedReply], previous: R.View? = nil) throws -> R.Delta {
        var index = 0
        return try R.readComplete(expected: grant, current: { self.grant }, now: { 120 }, previous: previous) { cursor in
            guard index < replies.count else { throw R.Failure.invalidOrStale }
            defer { index += 1 }
            XCTAssertEqual(cursor, replies[index].requestCursor)
            return replies[index]
        }
    }
    func testCanonicalCrossLanguageFixtureAndAdvisoryDelta() throws {
        let f = try fixture()
        let replies = try f.pages.map { try reply($0) }
        let first = try read(replies)
        XCTAssertEqual(first.view.links, f.expectedLinks)
        XCTAssertEqual(first.view.revision, f.revision)
        XCTAssertEqual(first.added, f.expectedLinks)
        XCTAssertTrue(first.removed.isEmpty)
        let oldURL = "https://www.vsrf.ru/lk/practice/claims/999"
        let old = R.View(accountScope: grant.accountScope, revision: 3, links: [oldURL])
        let delta = try read(replies, previous: old)
        XCTAssertEqual(delta.removed, [oldURL]) // advisory only; no registry mutation
        XCTAssertEqual(delta.view, first.view)
        XCTAssertTrue(try read(replies, previous: first.view).added.isEmpty)
    }
    func testNoPartialOnRevocationExpiryOrWrongScope() throws {
        let f = try fixture(); var authenticated: R.Admission? = grant; var reads = 0
        XCTAssertThrowsError(try R.readComplete(expected: grant, current: { authenticated }, now: { 120 }, previous: nil) { _ in
            reads += 1; authenticated = nil; return try self.reply(f.pages[0])
        })
        XCTAssertEqual(reads, 1)
        var time: Int64 = 120
        XCTAssertThrowsError(try R.readComplete(expected: grant, current: { self.grant }, now: { time }, previous: nil) { _ in
            time = 800; return try self.reply(f.pages[0])
        })
        for invalid in [R.Admission(accountScope: "other", role: 1, sessionDigest: grant.sessionDigest,
                                    deviceDigest: grant.deviceDigest, generation: grant.generation, issued: 100, expires: 800, consent: true),
                        R.Admission(accountScope: grant.accountScope, role: 0, sessionDigest: grant.sessionDigest,
                                    deviceDigest: grant.deviceDigest, generation: grant.generation, issued: 100, expires: 800, consent: true),
                        R.Admission(accountScope: grant.accountScope, role: 1, sessionDigest: grant.sessionDigest,
                                    deviceDigest: grant.deviceDigest, generation: grant.generation, issued: 100, expires: 800, consent: false)] {
            XCTAssertThrowsError(try R.readComplete(expected: invalid, current: { invalid }, now: { 120 }, previous: nil) { _ in
                XCTFail("Invalid grant must not fetch"); throw R.Failure.invalidOrStale
            })
        }
        let old = R.View(accountScope: String(repeating: "f", count: 64), revision: 0, links: [])
        XCTAssertThrowsError(try read(f.pages.map { try reply($0) }, previous: old))
        let changed = R.Admission(accountScope: grant.accountScope, role: 1, sessionDigest: grant.sessionDigest,
                                  deviceDigest: grant.deviceDigest, generation: String(repeating: "e", count: 64), issued: 100, expires: 800, consent: true)
        XCTAssertThrowsError(try read([reply(f.pages[0], grant: changed)]))
    }
    func testFreshAdmissionAtFinalReleaseAndClockRollback() throws {
        let f = try fixture()
        let replies = try f.pages.map { try reply($0) }
        var gates = 0, page = 0
        XCTAssertThrowsError(try R.readComplete(expected: grant, current: {
            gates += 1; return gates < 6 ? self.grant : nil
        }, now: { 120 }, previous: nil) { _ in
            defer { page += 1 }; return replies[page]
        })
        XCTAssertEqual(page, 2)
        var time: Int64 = 120
        XCTAssertThrowsError(try R.readComplete(expected: grant, current: { self.grant }, now: { time }, previous: nil) { _ in
            time = 119; return replies[0]
        })
    }
    func testExactCanonicalGrammarRejectsDuplicatesEscapesTypesAndExtraFields() throws {
        let f = try fixture()
        let first = f.pages[0]
        for raw in [first.body.replacingOccurrences(of: "\"offset\":0", with: "\"offset\":0,\"offset\":0"),
                    first.body.replacingOccurrences(of: "\"offset\":0", with: "\"offset\":0,\"note\":\"private\""),
                    first.body.replacingOccurrences(of: "\"offset\":0", with: "\"offset\":0.0"),
                    first.body.replacingOccurrences(of: "\"offset\":0", with: "\"offset\":00"),
                    first.body.replacingOccurrences(of: "\"revision\":9", with: "\"revision\":9223372036854775808"),
                    first.body.replacingOccurrences(of: "\"complete\":false", with: "\"complete\":0"),
                    first.body.replacingOccurrences(of: "https://", with: "https:\\/\\/"),
                    first.body.replacingOccurrences(of: "\"result\":{", with: "\"result\": {"),
                    first.body + "\n"] {
            XCTAssertThrowsError(try read([reply(first, body: raw)]))
        }
        XCTAssertThrowsError(try R.VerifiedReply(admission: grant, requestCursor: nil, requestDigest: first.requestDigest,
                                                 body: Data(repeating: 32, count: R.pageBytes + 1)))
    }
    func testMixedRevisionReplayCursorCycleRollbackAndIncomplete() throws {
        let f = try fixture()
        let a = f.pages[0], b = f.pages[1]
        let first = try reply(a), second = try reply(b)
        XCTAssertThrowsError(try read([first]))
        XCTAssertThrowsError(try read([first, reply(b, body: b.body.replacingOccurrences(of: "\"revision\":9", with: "\"revision\":10"))]))
        XCTAssertThrowsError(try read([first, reply(b, body: b.body.replacingOccurrences(of: b.requestDigest, with: a.requestDigest), digest: a.requestDigest)]))
        XCTAssertThrowsError(try read([first, reply(b, body: b.body.replacingOccurrences(of: "\"offset\":2", with: "\"offset\":0"))]))
        XCTAssertThrowsError(try read([first, second], previous: R.View(accountScope: grant.accountScope, revision: 10, links: [])))
        XCTAssertThrowsError(try read([first, second], previous: R.View(accountScope: grant.accountScope, revision: 9, links: [])))
        XCTAssertThrowsError(try read([first, reply(b, body: b.body.replacingOccurrences(of: "\"next\":null", with: "\"next\":\"" + a.requestDigest + "\""))]))
        let duplicate = b.body.replacingOccurrences(of: "https://www.vsrf.ru/lk/practice/claims/123", with: f.expectedLinks.first!)
        XCTAssertThrowsError(try read([first, reply(b, body: duplicate)]))
        // Nonterminal continuation that cycles back to the first continuation.
        let third = body(digest: b.requestDigest, revision: 9, offset: 2, total: 5,
                         links: ["https://www.vsrf.ru/lk/practice/claims/99"], complete: false, next: b.cursor)
        let unfinished = a.body.replacingOccurrences(of: "\"total\":4", with: "\"total\":5")
        XCTAssertThrowsError(try read([reply(a, body: unfinished), reply(b, body: third)]))
    }
    func testCanonicalURLMembershipNotFetchAuthority() throws {
        let f = try fixture()
        XCTAssertTrue(f.expectedLinks.allSatisfy(R.canonicalWireLink))
        for bad in ["http://kad.arbitr.ru/Card/00000000-0000-4000-8000-000000000002",
                    "https://kad.arbitr.ru/Card/00000000-0000-4000-8000-000000000002?private=x",
                    "https://kad.arbitr.ru/Card/00000000-0000-4000-8000-00000000000A",
                    "https://kad.arbitr.ru.evil.invalid/Card/00000000-0000-4000-8000-000000000002",
                    "https://x@kad.arbitr.ru/Card/00000000-0000-4000-8000-000000000002",
                    "https://synthetic.mo.sudrf.ru/modules.php?name=sud_delo&case_id=17&name_op=case&srv_num=1",
                    "https://synthetic.mo.sudrf.ru/modules.php?case_id=17&name=sud_delo&name_op=case&srv_num=0",
                    "https://synthetic.mo.sudrf.ru/modules.php?case_id=17&case_id=18&name=sud_delo&name_op=case&srv_num=1",
                    "https://www.vsrf.ru/lk/practice/claims/123#x", "https://www.mos-gorsud.ru/private"] {
            XCTAssertFalse(R.canonicalWireLink(bad))
        }
    }
    private func body(digest: String, revision: Int64, offset: Int64, total: Int64,
                      links: [String], complete: Bool, next: String?) -> String {
        let joined = links.map { "\"" + $0 + "\"" }.joined(separator: ",")
        let cursor = next.map { "\"" + $0 + "\"" } ?? "null"
        return "{\"reply_to\":\"\(digest)\",\"result\":{\"complete\":\(complete),\"links\":[\(joined)],\"next\":\(cursor),\"offset\":\(offset),\"revision\":\(revision),\"snapshot\":\"\(String(repeating: "a", count: 32))\",\"total\":\(total)}}"
    }
    func testMoreThan16000LinksWithoutRegistryCountCap() throws {
        let count = 16_579, revision = Int64(count + 10)
        var pages = [R.VerifiedReply](), cursor: String? = nil
        for start in stride(from: 0, to: count, by: R.pageItems) {
            let end = min(start + R.pageItems, count)
            let links = (start..<end).map { "https://kad.arbitr.ru/Card/00000000-0000-4000-8000-" + String(format: "%012llx", Int64($0)) }
            let digest = String(format: "%064llx", Int64(pages.count + 1))
            let next: String? = end == count ? nil : String(format: "%064llx", Int64(pages.count + 100))
            let data = Data(body(digest: digest, revision: revision, offset: Int64(start), total: Int64(count), links: links,
                                 complete: end == count, next: next).utf8)
            pages.append(try R.VerifiedReply(admission: grant, requestCursor: cursor, requestDigest: digest, body: data))
            cursor = next
        }
        XCTAssertEqual(try read(pages).view.links.count, count)
    }
}
