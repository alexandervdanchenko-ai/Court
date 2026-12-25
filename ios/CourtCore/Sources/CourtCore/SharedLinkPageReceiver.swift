import Foundation

/// Dormant, Foundation-only staging for the same synthetic page/1 protocol
/// as Android. No transport, login, cryptography, registry mutation, or URL
/// navigation. The future CourtCore verifier must authenticate AEAD, channel,
/// account, device, and exact encrypted request/reply binding first.
enum SharedLinkPageReceiver {
    enum Failure: Error, LocalizedError {
        case invalidOrStale
        var errorDescription: String? { "Invalid or stale shared-link page" }
    }

    static let pageItems = 2048
    static let pageBytes = 512 * 1024
    private static let guid = "[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
    private static let lowerGUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    private static let dns = "[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    private static let sudrfFields: Set<String> = ["name", "name_op", "srv_num", "case_id", "case_uid", "_uid", "delo_id", "_deloId", "new", "_new", "_hideJudge"]

    // These are opaque digests supplied by an independently verified grant,
    // not login data or a token. Phone only; never infer authority from a page.
    struct Admission: Equatable {
        let accountScope: String
        let role: Int
        let sessionDigest: String
        let deviceDigest: String
        let generation: String
        let issued: Int64
        let expires: Int64
        let consent: Bool
    }
    struct View: Equatable {
        let accountScope: String
        let revision: Int64
        let links: [String]
    }
    struct Delta {
        let view: View
        let added: [String]
        // Advisory ONLY: no permission to delete local cases, events or notes.
        let removed: [String]
    }
    struct VerifiedReply {
        let admission: Admission
        let requestCursor: String?
        let requestDigest: String
        fileprivate let body: Data
        // Internal module API for a future independent verifier, or synthetic
        // tests. This constructor does NOT authenticate bytes or a digest.
        init(admission: Admission, requestCursor: String?, requestDigest: String, body: Data) throws {
            guard (1...SharedLinkPageReceiver.pageBytes).contains(body.count) else { throw Failure.invalidOrStale }
            self.admission = admission; self.requestCursor = requestCursor
            self.requestDigest = requestDigest; self.body = body
        }
    }

    private static func matches(_ text: String, _ pattern: String) -> Bool {
        text.range(of: "^(?:" + pattern + ")$", options: .regularExpression) == (text.startIndex..<text.endIndex)
    }
    private static func hex64(_ text: String) -> Bool { matches(text, "[0-9a-f]{64}") }
    private static func hex32(_ text: String) -> Bool { matches(text, "[0-9a-f]{32}") }
    private static func number(_ text: String) -> Bool { matches(text, "[0-9]{1,20}") && text.contains(where: { $0 != "0" }) }

    /// Check already-canonical wire OUTPUT only, not a public fetch allowlist.
    /// Never open/navigate URLs or infer parser support from this function.
    static func canonicalWireLink(_ raw: String) -> Bool {
        guard (1...4096).contains(raw.utf8.count), raw.hasPrefix("https://"),
              raw.utf8.allSatisfy({ (33...126).contains($0) && ![UInt8(92),37,35,64].contains($0) }) else { return false }
        let rest = raw.dropFirst(8)
        guard let slash = rest.firstIndex(of: "/") else { return false }
        let host = String(rest[..<slash]), tail = String(rest[slash...])
        let parts = tail.split(separator: "?", maxSplits: 1, omittingEmptySubsequences: false)
        let path = String(parts[0]), query = parts.count == 2 ? String(parts[1]) : nil
        switch host {
        case "www.mos-gorsud.ru":
            return query == nil && matches(path, "/(?:mgs|(?:rs|ms)/[a-z0-9-]{1,80})/services/cases/[a-z0-9-]{1,80}/details/" + guid)
        case "kad.arbitr.ru": return query == nil && matches(path, "/Card/" + lowerGUID)
        case "www.vsrf.ru": return query == nil && matches(path, "/lk/practice/claims/[0-9]{1,20}")
        default:
            return host.hasSuffix(".sudrf.ru") && host.split(separator: ".", omittingEmptySubsequences: false).allSatisfy({ matches(String($0), dns) })
                && path == "/modules.php" && sudrf(query)
        }
    }
    private static func sudrf(_ query: String?) -> Bool {
        guard let query = query else { return false }
        var fields: [String:String] = [:], keys: [String] = []
        for pair in query.split(separator: "&", omittingEmptySubsequences: false) {
            let parts = pair.split(separator: "=", maxSplits: 1, omittingEmptySubsequences: false)
            guard parts.count == 2 else { return false }
            let key = String(parts[0]), value = String(parts[1])
            guard sudrfFields.contains(key), !value.isEmpty, fields[key] == nil else { return false }
            fields[key] = value; keys.append(key)
        }
        let selectors = ["case_id", "case_uid", "_uid"].filter { fields[$0] != nil }
        guard keys == keys.sorted(), fields["name"] == "sud_delo", fields["name_op"] == "case",
              number(fields["srv_num"] ?? ""), selectors.count == 1,
              !(fields["delo_id"] != nil && fields["_deloId"] != nil),
              !(fields["new"] != nil && fields["_new"] != nil) else { return false }
        return fields.allSatisfy { item in
            switch item.key {
            case "name", "name_op": return true
            case "srv_num", "case_id", "delo_id", "_deloId": return number(item.value)
            case "case_uid", "_uid": return matches(item.value, "(?:" + guid + "|[0-9A-Fa-f]{32})")
            case "new", "_new", "_hideJudge": return item.value == "0" || item.value == "1"
            default: return false
            }
        }
    }

    private struct Page {
        let replyTo: String
        let complete: Bool
        let links: [String]
        let next: String?
        let offset: Int64
        let revision: Int64
        let snapshot: String
        let total: Int64
    }
    /// A finite grammar for exact canonical sorted compact ASCII page/1 JSON.
    /// No generic JSON decoder: duplicate keys, unknown fields, wrong order,
    /// escapes, non-integer types, extra nesting, whitespace and trailing data
    /// are rejected before building a view. No normalization of raw encrypted
    /// transport plaintext here; that separate strict verifier is still absent.
    private struct Parser {
        let bytes: [UInt8]
        var index = 0
        var peek: UInt8? { index < bytes.count ? bytes[index] : nil }
        init(_ body: Data) throws {
            guard (1...SharedLinkPageReceiver.pageBytes).contains(body.count), body.allSatisfy({ (32...126).contains($0) && $0 != 92 }) else { throw Failure.invalidOrStale }
            bytes = Array(body)
        }
        mutating func literal(_ text: String) throws {
            let pattern = Array(text.utf8)
            guard pattern.count <= bytes.count - index, bytes[index..<index + pattern.count].elementsEqual(pattern) else { throw Failure.invalidOrStale }
            index += pattern.count
        }
        mutating func string(_ limit: Int) throws -> String {
            try literal("\"")
            let start = index
            while let b = peek, b != 34 {
                guard index - start < limit else { throw Failure.invalidOrStale }
                index += 1
            }
            let value = String(decoding: bytes[start..<index], as: UTF8.self)
            try literal("\"")
            return value
        }
        mutating func integer() throws -> Int64 {
            let start = index
            while let b = peek, (48...57).contains(b) {
                guard index - start < 19 else { throw Failure.invalidOrStale }; index += 1
            }
            guard index > start, !(index - start > 1 && bytes[start] == 48),
                  let value = Int64(String(decoding: bytes[start..<index], as: UTF8.self)) else { throw Failure.invalidOrStale }
            return value
        }
        mutating func boolean() throws -> Bool {
            if peek == 116 { try literal("true"); return true }
            try literal("false"); return false
        }
        mutating func parse() throws -> Page {
            try literal("{\"reply_to\":"); let replyTo = try string(64)
            try literal(",\"result\":{\"complete\":"); let complete = try boolean()
            try literal(",\"links\":["); var links: [String] = []
            if peek != 93 {
                while true {
                    guard links.count < SharedLinkPageReceiver.pageItems else { throw Failure.invalidOrStale }
                    links.append(try string(4096))
                    if peek != 44 { break }; try literal(",")
                }
            }
            try literal("],\"next\":")
            let next: String?
            if peek == 110 { try literal("null"); next = nil } else { next = try string(64) }
            try literal(",\"offset\":"); let offset = try integer()
            try literal(",\"revision\":"); let revision = try integer()
            try literal(",\"snapshot\":"); let snapshot = try string(32)
            try literal(",\"total\":"); let total = try integer()
            try literal("}}")
            guard index == bytes.count else { throw Failure.invalidOrStale }
            return Page(replyTo: replyTo, complete: complete, links: links, next: next, offset: offset,
                        revision: revision, snapshot: snapshot, total: total)
        }
    }

    private static func validate(_ grant: Admission, _ time: Int64) throws {
        guard grant.consent, grant.role == 1, hex64(grant.accountScope), hex64(grant.sessionDigest),
              hex64(grant.deviceDigest), hex64(grant.generation), grant.issued >= 0,
              grant.expires > grant.issued, grant.expires - grant.issued <= 900,
              time >= grant.issued, time < grant.expires else { throw Failure.invalidOrStale }
    }

    /// Synchronous, pure staging only; a future async channel must perform
    /// its own verified I/O off the UI thread, recheck admission at publish.
    static func readComplete(expected: Admission, current: () -> Admission?, now: () -> Int64,
                             previous: View?, fetchVerified: (String?) throws -> VerifiedReply) throws -> Delta {
        var lastTime: Int64? = nil
        func gate() throws {
            let time = now()
            try validate(expected, time)
            guard lastTime.map({ time >= $0 }) ?? true, current() == expected else { throw Failure.invalidOrStale }
            lastTime = time
        }
        try gate()
        if let prior = previous {
            guard prior.accountScope == expected.accountScope, prior.revision >= 0,
                  prior.links == Array(Set(prior.links)).sorted(), prior.links.allSatisfy(canonicalWireLink) else { throw Failure.invalidOrStale }
        }
        var staged = Set<String>(), usedCursors = Set<String>(), requestDigests = Set<String>()
        var cursor: String? = nil, snapshot: String? = nil, revision: Int64 = -1, total: Int64 = -1
        while true {
            try gate()
            let reply = try fetchVerified(cursor)
            try gate()
            guard reply.admission == expected, reply.requestCursor == cursor, hex64(reply.requestDigest),
                  requestDigests.insert(reply.requestDigest).inserted else { throw Failure.invalidOrStale }
            var parser = try Parser(reply.body)
            let page = try parser.parse()
            guard page.replyTo == reply.requestDigest, hex32(page.snapshot), page.total <= page.revision,
                  page.offset == Int64(staged.count) else { throw Failure.invalidOrStale }
            if snapshot == nil {
                snapshot = page.snapshot; revision = page.revision; total = page.total
                guard previous.map({ revision >= $0.revision }) ?? true else { throw Failure.invalidOrStale }
            } else {
                guard snapshot == page.snapshot, revision == page.revision, total == page.total else { throw Failure.invalidOrStale }
            }
            guard !page.links.isEmpty || total == 0 else { throw Failure.invalidOrStale }
            for link in page.links {
                guard canonicalWireLink(link), staged.insert(link).inserted else { throw Failure.invalidOrStale }
            }
            let count = Int64(staged.count)
            let done = count == total
            guard count <= total, page.complete == done else { throw Failure.invalidOrStale }
            if done {
                guard page.next == nil else { throw Failure.invalidOrStale }
                let after = staged.sorted(), before = Set(previous?.links ?? [])
                if let prior = previous, prior.revision == revision, prior.links != after { throw Failure.invalidOrStale }
                let result = Delta(view: View(accountScope: expected.accountScope, revision: revision, links: after),
                                   added: after.filter { !before.contains($0) }, removed: before.subtracting(staged).sorted())
                try gate()
                return result
            }
            guard let successor = page.next, hex64(successor), usedCursors.insert(successor).inserted else { throw Failure.invalidOrStale }
            cursor = successor
        }
    }
}
