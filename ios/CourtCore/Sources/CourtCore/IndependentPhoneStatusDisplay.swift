import Foundation

/// Dormant, foreground-serialized display-only consumer for existing server
/// mobile_status.py v1. No transport, login, key loading, token or operation
/// permission; independently authenticated Context and pinned verifier required.
enum IndependentPhoneStatusDisplay {
    enum Failure: Error, LocalizedError {
        case notConfirmed
        var errorDescription: String? { "Phone status not confirmed" }
    }
    enum Kind: Equatable { case unknown, unknownOffline, confirmed }
    struct View: Equatable {
        let kind: Kind
        let checkedAt: Int64?
        let accessUntil: Int64?
        fileprivate init(_ kind: Kind, checkedAt: Int64? = nil, accessUntil: Int64? = nil) {
            self.kind = kind; self.checkedAt = checkedAt; self.accessUntil = accessUntil
        }
        func kindAt(_ now: Int64) -> Kind {
            guard kind == .confirmed else { return kind }
            guard let checkedAt = checkedAt, let accessUntil = accessUntil,
                  checkedAt <= now, now < accessUntil else { return .unknown }
            return .confirmed
        }
        // Formatting only. The short signed status validity is not a paid term.
        func message(at now: Int64, formatTime: (Int64) -> String) -> String {
            switch kindAt(now) {
            case .unknown: return "Статус доступа не подтверждён."
            case .unknownOffline: return "Нет связи. Статус доступа неизвестен."
            case .confirmed:
                guard let checkedAt = checkedAt, let accessUntil = accessUntil else {
                    return "Статус доступа не подтверждён."
                }
                return "Проверка доступа: " + formatTime(checkedAt) + ". Действительна до "
                    + formatTime(accessUntil) + ". Это срок проверки, а не срок подписки."
            }
        }
    }
    struct Context: Equatable, CustomStringConvertible {
        let admission: SharedLinkPageReceiver.Admission
        let deviceID: String
        let expectedGrantTag: String
        let keyID: String
        var description: String { "IndependentPhoneStatusContext(redacted)" }
    }
    final class Request: CustomStringConvertible {
        fileprivate let nonce: String
        fileprivate init(_ nonce: String) { self.nonce = nonce }
        var description: String { "IndependentPhoneStatusRequest(redacted)" }
    }
    /// Share across local rekey/re-pair for controller lifetime. Not durable
    /// server nonce admission or CSPRNG; fresh unpredictable nonce supplied by
    /// the future approved foreground authority. No persistence or credentials.
    final class NonceFence {
        private let lock = NSLock()
        private var seen = Set<String>()
        fileprivate func claim(_ nonce: String) throws {
            try IndependentPhoneStatusDisplay.checkNonce(nonce)
            lock.lock(); defer { lock.unlock() }
            guard seen.insert(nonce).inserted else { throw Failure.notConfirmed }
        }
    }
    private static let maxBytes = 4096
    private static let maxTime: Int64 = 4_102_444_800
    private static let ttl: Int64 = 60
    private static let fields: Set<String> = ["v", "audience", "key_id", "device_id",
                                               "grant_tag", "nonce", "checked_at", "access_until"]
    private static func matches(_ s: String, _ pattern: String) -> Bool {
        guard let range = s.range(of: "^(?:" + pattern + ")$", options: .regularExpression) else { return false }
        return range == (s.startIndex..<s.endIndex)
    }
    private static func hex(_ s: String) -> Bool { matches(s, "[0-9a-f]{64}") }
    private static func checkNonce(_ s: String) throws {
        guard matches(s, "[A-Za-z0-9_-]{22}"),
              let data = Data(base64Encoded: s.replacingOccurrences(of: "-", with: "+")
                .replacingOccurrences(of: "_", with: "/") + "=="), data.count == 16,
              data.base64EncodedString().replacingOccurrences(of: "+", with: "-")
                .replacingOccurrences(of: "/", with: "_").replacingOccurrences(of: "=", with: "") == s else {
            throw Failure.notConfirmed
        }
    }
    private static func checkContext(_ expected: Context, current: Context?, now: Int64) throws {
        let a = expected.admission
        guard current == expected, a.role == 1, a.consent,
              [a.accountScope, a.sessionDigest, a.deviceDigest, a.generation, expected.expectedGrantTag].allSatisfy(hex),
              matches(expected.deviceID, "[A-Za-z0-9_-]{16,64}"), matches(expected.keyID, "[A-Za-z0-9_-]{1,32}"),
              1 <= a.issued, a.issued <= now, now < a.expires, a.expires <= maxTime,
              (1...900).contains(a.expires - a.issued) else { throw Failure.notConfirmed }
    }
    private static func equalTag(_ a: String, _ b: String) -> Bool {
        let aa = Array(a.utf8), bb = Array(b.utf8)
        guard aa.count == bb.count else { return false }
        var difference: UInt8 = 0
        for i in aa.indices { difference |= aa[i] ^ bb[i] }
        return difference == 0
    }

    /// Finite parser for existing two-object ASCII status envelope. Spaces
    /// outside strings and arbitrary key order are accepted; duplicate keys,
    /// escape sequences, unknown fields, arrays, extra nesting, coercions,
    /// noncanonical integers and trailing bytes are rejected BEFORE canonical
    /// signed bytes are assembled. Do not JSONSerialization a raw envelope.
    private struct WireParser {
        let bytes: [UInt8]
        var pos = 0
        var peek: UInt8? { pos < bytes.count ? bytes[pos] : nil }
        init(_ raw: Data) throws {
            guard (1...IndependentPhoneStatusDisplay.maxBytes).contains(raw.count),
                  raw.allSatisfy({ (32...126).contains($0) && $0 != 92 }) else { throw Failure.notConfirmed }
            bytes = Array(raw)
        }
        mutating func spaces() { while peek == 32 { pos += 1 } }
        mutating func take(_ byte: UInt8) throws {
            spaces()
            guard peek == byte else { throw Failure.notConfirmed }
            pos += 1
        }
        mutating func string() throws -> String {
            try take(34)
            let start = pos
            while let b = peek, b != 34 { pos += 1 }
            guard peek == 34 else { throw Failure.notConfirmed }
            let value = String(decoding: bytes[start..<pos], as: UTF8.self)
            pos += 1
            return value
        }
        mutating func time() throws -> Int64 {
            spaces()
            let start = pos
            while let b = peek, (48...57).contains(b) { pos += 1 }
            let text = String(decoding: bytes[start..<pos], as: UTF8.self)
            guard IndependentPhoneStatusDisplay.matches(text, "[1-9][0-9]{0,9}"), let value = Int64(text),
                  (1...IndependentPhoneStatusDisplay.maxTime).contains(value) else { throw Failure.notConfirmed }
            return value
        }
        enum Value {
            case string(String), time(Int64)
            var stringValue: String? { if case let .string(s) = self { return s }; return nil }
            var timeValue: Int64? { if case let .time(t) = self { return t }; return nil }
        }
        mutating func payload() throws -> [String: Value] {
            try take(123)
            var values: [String: Value] = [:]
            while true {
                let key = try string()
                guard IndependentPhoneStatusDisplay.fields.contains(key), values[key] == nil else { throw Failure.notConfirmed }
                try take(58)
                if ["v", "checked_at", "access_until"].contains(key) {
                    values[key] = .time(try time())
                } else {
                    values[key] = .string(try string())
                }
                spaces()
                if peek == 125 { pos += 1; break }
                try take(44)
            }
            guard Set(values.keys) == IndependentPhoneStatusDisplay.fields else { throw Failure.notConfirmed }
            return values
        }
        mutating func envelope() throws -> ([String: Value], String) {
            try take(123)
            var p: [String: Value]? = nil
            var sig: String? = nil
            while true {
                let key = try string()
                try take(58)
                switch key {
                case "payload":
                    guard p == nil else { throw Failure.notConfirmed }
                    p = try payload()
                case "sig":
                    guard sig == nil else { throw Failure.notConfirmed }
                    sig = try string()
                default: throw Failure.notConfirmed
                }
                spaces()
                if peek == 125 { pos += 1; break }
                try take(44)
            }
            spaces()
            guard pos == bytes.count, let p = p, let sig = sig else { throw Failure.notConfirmed }
            return (p, sig)
        }
    }
    private static func verify(_ raw: Data, expected: Context, nonce: String, now: Int64,
                               verifier: (Data, Data) throws -> Bool) throws -> (Int64, Int64) {
        try checkNonce(nonce)
        var parser = try WireParser(raw)
        let (p, encoded) = try parser.envelope()
        guard p["v"]?.timeValue == 1, p["audience"]?.stringValue == "courtmonitor-commercial-mobile",
              p["key_id"]?.stringValue == expected.keyID, p["device_id"]?.stringValue == expected.deviceID,
              p["nonce"]?.stringValue == nonce, let tag = p["grant_tag"]?.stringValue, hex(tag),
              equalTag(tag, expected.expectedGrantTag),
              let checked = p["checked_at"]?.timeValue, let until = p["access_until"]?.timeValue,
              checked <= now, now < until, (1...ttl).contains(until - checked),
              encoded.utf8.count == 88, let signature = Data(base64Encoded: encoded),
              signature.count == 64, signature.base64EncodedString() == encoded else { throw Failure.notConfirmed }

        // All interpolated strings matched exact independently trusted ASCII
        // field values above. These keys are sorted exactly per keys.canonical.
        let canonical = "{\"access_until\":" + String(until)
            + ",\"audience\":\"courtmonitor-commercial-mobile\",\"checked_at\":" + String(checked)
            + ",\"device_id\":\"" + expected.deviceID + "\",\"grant_tag\":\"" + tag
            + "\",\"key_id\":\"" + expected.keyID + "\",\"nonce\":\"" + nonce + "\",\"v\":1}"
        guard try verifier(Data(canonical.utf8), signature) else { throw Failure.notConfirmed }
        return (checked, until)
    }

    /// Single foreground serialized caller only. Current context and verifier
    /// must be supplied by future separately accepted local authority. No
    /// network/actor/task or threading automation. Epoch object identity also
    /// prevents a reentrant callback from publishing into a newer request.
    final class Controller {
        private final class Epoch {}
        private let expected: Context
        private let current: () -> Context?
        private let now: () -> Int64
        private let verifier: (Data, Data) throws -> Bool
        private let nonceFence: NonceFence
        private var epoch = Epoch()
        private var lastTime: Int64 = -1
        private var pending: Request?
        private var shown = View(.unknown)
        init(expected: Context, current: @escaping () -> Context?, now: @escaping () -> Int64,
             verifier: @escaping (Data, Data) throws -> Bool, nonceFence: NonceFence) {
            self.expected = expected; self.current = current; self.now = now
            self.verifier = verifier; self.nonceFence = nonceFence
        }
        private func clear() {
            epoch = Epoch()
            pending = nil
            shown = View(.unknown)
        }
        // Also call at foreground exit or explicit authority invalidation.
        func invalidate() { clear() }
        private func gate(_ online: Bool, attempt: Epoch) throws -> Int64 {
            guard online, epoch === attempt else { throw Failure.notConfirmed }
            let time = now()
            let context = current()
            guard epoch === attempt, time >= lastTime else { throw Failure.notConfirmed }
            try IndependentPhoneStatusDisplay.checkContext(expected, current: context, now: time)
            lastTime = time
            return time
        }
        func begin(nonce: String, online: Bool) throws -> Request {
            clear()
            let attempt = epoch
            do {
                _ = try gate(online, attempt: attempt)
                try nonceFence.claim(nonce)
                guard epoch === attempt else { throw Failure.notConfirmed }
                let request = Request(nonce)
                pending = request
                return request
            } catch {
                if epoch === attempt { clear() }
                throw Failure.notConfirmed
            }
        }
        func accept(_ request: Request, raw: Data, online: Bool) -> Bool {
            guard pending === request else { return false }
            let attempt = epoch
            pending = nil  // spend BEFORE parsing or invoking verifier
            shown = View(.unknown)
            do {
                let start = try gate(online, attempt: attempt)
                let (checked, signedUntil) = try IndependentPhoneStatusDisplay.verify(raw, expected: expected,
                    nonce: request.nonce, now: start, verifier: verifier)
                let completed = try gate(online, attempt: attempt)
                let until = min(signedUntil, expected.admission.expires)
                guard checked <= completed, completed < until,
                      epoch === attempt, pending == nil else { throw Failure.notConfirmed }
                shown = View(.confirmed, checkedAt: checked, accessUntil: until)
                return true
            } catch {
                if epoch === attempt { clear() }
                return false
            }
        }
        func display(online: Bool) -> View {
            if !online {
                clear()
                return View(.unknownOffline)
            }
            let attempt = epoch
            do {
                let time = try gate(online, attempt: attempt)
                if shown.kindAt(time) != .confirmed { shown = View(.unknown) }
                return shown
            } catch {
                if epoch === attempt { clear() }
                return View(.unknown)
            }
        }
    }
}
