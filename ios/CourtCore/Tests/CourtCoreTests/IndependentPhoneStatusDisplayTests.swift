import Foundation
import XCTest
import CryptoKit
@testable import CourtCore

/// Fixture-only tests. SHA512 here reproduces the existing NON-signature
/// callback in server tests, not Ed25519 or an actual signer/key.
final class IndependentPhoneStatusDisplayTests: XCTestCase {
    typealias S = IndependentPhoneStatusDisplay
    private struct Fixture {
        let payload: [String: Any]
        let payloadBytes: Data
        let envelopeBytes: Data
        let checked: Int64
        let device: String
        let grant: String
        let key: String
    }
    private func fixture() throws -> Fixture {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "phone_status_display_fixture",
                                                   withExtension: "json", subdirectory: "Fixtures"))
        let raw = try Data(contentsOf: url)
        let f = try XCTUnwrap(JSONSerialization.jsonObject(with: raw) as? [String: Any])
        let envelope = try XCTUnwrap(f["envelope"] as? [String: Any])
        let p = try XCTUnwrap(envelope["payload"] as? [String: Any])
        return Fixture(payload: p, payloadBytes: Data(try XCTUnwrap(f["canonical_payload_utf8"] as? String).utf8),
                       envelopeBytes: Data(try XCTUnwrap(f["canonical_envelope_utf8"] as? String).utf8),
                       checked: try XCTUnwrap((p["checked_at"] as? NSNumber)?.int64Value),
                       device: try XCTUnwrap(p["device_id"] as? String),
                       grant: try XCTUnwrap(p["grant_tag"] as? String), key: try XCTUnwrap(p["key_id"] as? String))
    }
    private func nonce(_ byte: UInt8) -> String {
        Data(repeating: byte, count: 16).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }
    private func dummy(_ bytes: Data) -> Data {
        Data(SHA512.hash(data: Data("synthetic-dummy-signature/".utf8) + bytes))
    }
    private func verify(_ bytes: Data, _ sig: Data) -> Bool { dummy(bytes) == sig }
    private func canonical(_ obj: Any) throws -> Data {
        try JSONSerialization.data(withJSONObject: obj, options: [.sortedKeys, .withoutEscapingSlashes])
    }
    private func wire(_ f: Fixture, changes: [String: Any] = [:]) throws -> Data {
        var p = f.payload
        for (k,v) in changes { p[k] = v }
        return try canonical(["payload": p, "sig": dummy(canonical(p)).base64EncodedString()])
    }
    private func context(_ f: Fixture, generation: String = String(repeating: "d", count: 64),
                         expiry: Int64? = nil, role: Int = 1, consent: Bool = true) -> S.Context {
        S.Context(admission: .init(accountScope: String(repeating: "a", count: 64), role: role,
                  sessionDigest: String(repeating: "b", count: 64), deviceDigest: String(repeating: "c", count: 64),
                  generation: generation, issued: f.checked - 1, expires: expiry ?? f.checked + 100, consent: consent),
                  deviceID: f.device, expectedGrantTag: f.grant, keyID: f.key)
    }
    private func controller(_ f: Fixture, context ctx: S.Context? = nil, current: (() -> S.Context?)? = nil,
                            now: (() -> Int64)? = nil, verifier: ((Data, Data) throws -> Bool)? = nil,
                            fence: S.NonceFence = S.NonceFence()) -> S.Controller {
        let expected = ctx ?? context(f)
        return S.Controller(expected: expected, current: current ?? { expected }, now: now ?? { f.checked },
                            verifier: verifier ?? { self.verify($0, $1) }, nonceFence: fence)
    }

    func testExactFixtureAndFormatter() throws {
        let f = try fixture()
        XCTAssertEqual(try canonical(f.payload), f.payloadBytes)
        XCTAssertEqual(try wire(f), f.envelopeBytes)
        let c = controller(f, verifier: { bytes, sig in
            XCTAssertEqual(bytes, f.payloadBytes)
            return self.verify(bytes, sig)
        })
        XCTAssertEqual(c.display(online: true).kind, .unknown)
        let r = try c.begin(nonce: nonce(97), online: true)
        XCTAssertTrue(c.accept(r, raw: f.envelopeBytes, online: true))
        let shown = c.display(online: true)
        XCTAssertEqual(shown.kind, .confirmed)
        XCTAssertEqual(shown.accessUntil, f.checked + 60)
        XCTAssertEqual(shown.kindAt(f.checked + 60), .unknown)
        XCTAssertTrue(shown.message(at: f.checked, formatTime: { String($0) }).contains("не срок подписки"))
        XCTAssertFalse(shown.message(at: f.checked+60, formatTime: { String($0) }).contains("Действительна"))
        XCTAssertFalse(c.accept(r, raw: f.envelopeBytes, online: true))
        XCTAssertEqual(c.display(online: true).kind, .confirmed)
    }
    func testArbitraryOrderAndSpacesDoNotChangeSignedCanonicalBytes() throws {
        let f = try fixture(), sig = dummy(f.payloadBytes).base64EncodedString()
        let raw = Data(("{ \"sig\" : \"" + sig + "\" , \"payload\" : " +
                        String(decoding: f.payloadBytes, as: UTF8.self) + " }").utf8)
        let c = controller(f, verifier: { bytes, sig in
            XCTAssertEqual(bytes, f.payloadBytes)
            return self.verify(bytes, sig)
        })
        XCTAssertTrue(c.accept(try c.begin(nonce: nonce(97), online: true), raw: raw, online: true))
    }
    func testMalformedDuplicateAndPrivateFieldsRejectBeforeVerifier() throws {
        let f = try fixture()
        let good = String(decoding: f.envelopeBytes, as: UTF8.self)
        let invalid = [
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":1,\"v\":1").utf8),
            Data(good.replacingOccurrences(of: "\"payload\":", with: "\"payload\":{},\"payload\":").utf8),
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":01").utf8),
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":1.0").utf8),
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":true").utf8),
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":\"1\"").utf8),
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":[]").utf8),
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":{}").utf8),
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":1,\"generation\":\"x\"").utf8),
            Data(good.replacingOccurrences(of: "\"v\":1", with: "\"v\":1,\"notes\":\"private\"").utf8),
            Data((good + "\n").utf8), Data(repeating: 32, count: 4097),
            try wire(f, changes: ["access_until": f.checked+61]),
            try wire(f, changes: ["checked_at": true]),
            try wire(f, changes: ["key_id": "wrong"]),
            try wire(f, changes: ["device_id": "synthetic_other_phone"]),
            try wire(f, changes: ["grant_tag": String(repeating: "f", count: 64)]),
            try wire(f, changes: ["nonce": nonce(98)]),
        ]
        for raw in invalid {
            let c = controller(f, verifier: { _,_ in XCTFail("Malformed status reached verifier"); return true })
            let request = try c.begin(nonce: nonce(97), online: true)
            XCTAssertFalse(c.accept(request, raw: raw, online: true))
            XCTAssertEqual(c.display(online: true).kind, .unknown)
            XCTAssertFalse(c.accept(request, raw: f.envelopeBytes, online: true))
        }
    }
    func testOfflineAndExplicitInvalidationClearStatus() throws {
        let f = try fixture(), c = controller(f)
        XCTAssertTrue(c.accept(try c.begin(nonce: nonce(97), online: true), raw: f.envelopeBytes, online: true))
        XCTAssertEqual(c.display(online: false).kind, .unknownOffline)
        XCTAssertEqual(c.display(online: true).kind, .unknown)
        let pending = try c.begin(nonce: nonce(98), online: true)
        c.invalidate()
        XCTAssertFalse(c.accept(pending, raw: try wire(f, changes: ["nonce": nonce(98)]), online: true))
    }
    func testWrongSignatureAndVerifierDenial() throws {
        let f = try fixture()
        let invalid = try canonical(["payload": f.payload, "sig": Data(repeating: 0, count: 64).base64EncodedString()])
        let c = controller(f)
        XCTAssertFalse(c.accept(try c.begin(nonce: nonce(97), online: true), raw: invalid, online: true))
        let denied = controller(f, verifier: { _,_ in false })
        XCTAssertFalse(denied.accept(try denied.begin(nonce: nonce(97), online: true), raw: f.envelopeBytes, online: true))
    }
    func testOldCallbackAndSharedNonceFenceAcrossRekey() throws {
        let f = try fixture(), fence = S.NonceFence()
        let oldContext = context(f)
        var current = oldContext
        let c = controller(f, context: oldContext, current: { current }, fence: fence)
        let stale = try c.begin(nonce: nonce(97), online: true)
        let fresh = try c.begin(nonce: nonce(98), online: true)
        XCTAssertFalse(c.accept(stale, raw: f.envelopeBytes, online: true))
        XCTAssertTrue(c.accept(fresh, raw: try wire(f, changes: ["nonce": nonce(98)]), online: true))
        current = context(f, generation: String(repeating: "e", count: 64))
        XCTAssertEqual(c.display(online: true).kind, .unknown)
        let rekey = controller(f, context: current, current: { current }, fence: fence)
        XCTAssertThrowsError(try rekey.begin(nonce: nonce(98), online: true))
        XCTAssertTrue(rekey.accept(try rekey.begin(nonce: nonce(99), online: true),
                                  raw: try wire(f, changes: ["nonce": nonce(99)]), online: true))
    }
    func testCurrentContextChangesDuringVerify() throws {
        let f = try fixture(), original = context(f)
        var current: S.Context? = original
        let c = controller(f, context: original, current: { current }, verifier: { bytes, sig in
            current = self.context(f, generation: String(repeating: "e", count: 64))
            return self.verify(bytes, sig)
        })
        XCTAssertFalse(c.accept(try c.begin(nonce: nonce(97), online: true), raw: f.envelopeBytes, online: true))
        XCTAssertEqual(c.display(online: true).kind, .unknown)
    }
    func testReentrantNewRequestCannotBeOverwritten() throws {
        let f = try fixture()
        var c: S.Controller!
        var later: S.Request?
        var reenter = true
        c = controller(f, verifier: { bytes, sig in
            if reenter {
                reenter = false
                later = try c.begin(nonce: self.nonce(98), online: true)
            }
            return self.verify(bytes, sig)
        })
        XCTAssertFalse(c.accept(try c.begin(nonce: nonce(97), online: true), raw: f.envelopeBytes, online: true))
        XCTAssertTrue(c.accept(try XCTUnwrap(later), raw: try wire(f, changes: ["nonce": nonce(98)]), online: true))
        XCTAssertEqual(c.display(online: true).kind, .confirmed)
    }
    func testLocalExpiryCapRollbackAndConsent() throws {
        let f = try fixture()
        var time = f.checked
        let c = controller(f, context: context(f, expiry: f.checked+5), now: { time })
        XCTAssertTrue(c.accept(try c.begin(nonce: nonce(97), online: true), raw: f.envelopeBytes, online: true))
        XCTAssertEqual(c.display(online: true).accessUntil, f.checked+5)
        time = f.checked+5
        XCTAssertEqual(c.display(online: true).kind, .unknown)
        time = f.checked-1
        let rollback = controller(f, now: { time })
        time = f.checked
        let request = try rollback.begin(nonce: nonce(98), online: true)
        time -= 1
        XCTAssertFalse(rollback.accept(request, raw: try wire(f, changes: ["nonce": nonce(98)]), online: true))
        for bad in [context(f, role: 0), context(f, consent: false)] {
            XCTAssertThrowsError(try controller(f, context: bad).begin(nonce: nonce(97), online: true))
        }
    }
}
