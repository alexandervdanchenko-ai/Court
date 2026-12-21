import CryptoKit
import XCTest
@testable import CourtCore

final class WifiTests: XCTestCase {
    private let encodedKey = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
    private let oneTimeCode = "AAECAwQFBgcICQoLDA0ODw" // 16 decoded bytes, unpadded base64url
    private let pin = String(repeating: "ab", count: 32)

    private func key() throws -> SyncKey { try SyncKey(pairCode: encodedKey) }

    private func wifiPair(host: String = "https://192.168.1.20:47651",
                          code: String? = nil, fingerprint: String? = nil,
                          node: String = "pc-node_1", bootstrap: Bool = false) -> String {
        var components = URLComponents()
        components.scheme = "courtmon"
        components.host = "pair"
        var items = [
            URLQueryItem(name: "v", value: "2"),
            URLQueryItem(name: "k", value: encodedKey),
            URLQueryItem(name: "h", value: host),
            URLQueryItem(name: "o", value: code ?? oneTimeCode),
            URLQueryItem(name: "fp", value: fingerprint ?? pin),
            URLQueryItem(name: "n", value: node),
        ]
        if bootstrap {
            items.append(URLQueryItem(name: "r", value: "https://relay.example:8443/root"))
            items.append(URLQueryItem(name: "a", value: "firm/key="))
        }
        components.queryItems = items
        return components.string!
    }

    private func outboxFile() -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent("wifi-tests-\(UUID().uuidString)")
            .appendingPathComponent("outbox.json")
    }

    private func snapshot(v: Int = 2, node: String = "pc-node_1", seq: Int64 = 7) throws -> Snapshot {
        let json: [String: Any] = [
            "v": v,
            "generated": "2026-12-21 10:40",
            "node": node,
            "snapshot_seq": seq,
            "generated_utc": 1_800_000_000_000,
            "cases": [],
        ]
        return try JSONDecoder().decode(Snapshot.self, from: JSONSerialization.data(withJSONObject: json))
    }

    func testPairInfoWifiV2AndOptionalBootstrap() throws {
        let uppercasePin = String(repeating: "AB", count: 32)
        let pair = try PairInfo(wifiPair(fingerprint: uppercasePin, bootstrap: true))
        XCTAssertEqual(pair.version, 2)
        XCTAssertEqual(pair.key.raw, Data(0..<32))
        XCTAssertEqual(pair.wifi?.endpoint.url.absoluteString, "https://192.168.1.20:47651")
        XCTAssertEqual(pair.wifi?.endpoint.pinnedSPKI, String(repeating: "ab", count: 32))
        XCTAssertEqual(pair.wifi?.endpoint.pcNode, "pc-node_1")
        XCTAssertEqual(pair.wifi?.code, oneTimeCode)
        XCTAssertEqual(pair.relay?.absoluteString, "https://relay.example:8443/root")
        XCTAssertEqual(pair.activationKey, "firm/key=")

        let hexPair = try PairInfo(wifiPair(code: String(repeating: "01", count: 16)))
        XCTAssertNotNil(hexPair.wifi)
        let relayOnly = try PairInfo("courtmon://pair?v=2&k=\(encodedKey)&r=https%3A%2F%2Frelay.example&a=key")
        XCTAssertNil(relayOnly.wifi)
        XCTAssertEqual(relayOnly.relay?.host, "relay.example")
        let legacy = try PairInfo("courtmon://pair?k=\(encodedKey)&g=abc&t=token")
        XCTAssertNil(legacy.wifi)
        XCTAssertEqual(legacy.gist, "abc")
    }

    func testPairInfoRejectsInvalidWifiParameters() throws {
        for host in [
            "http://192.168.1.20:47651",
            "https://user@192.168.1.20:47651",
            "https://user:pass@192.168.1.20:47651",
            "https://192.168.1.20:47651/?x=1",
            "https://192.168.1.20:47651/#fragment",
            "https:///missing-host",
        ] {
            XCTAssertThrowsError(try PairInfo(wifiPair(host: host)), host)
        }
        for invalidCode in [
            "",
            "AAECAwQFBgcICQoLDA0O",   // 15 bytes
            String(repeating: "01", count: 15),
            "AAAAAAAAAAAAAAAAAAAAAA==", // padding is not canonical base64url in QR
            "not+base64url+AAAAAAAA",
            "A",
        ] {
            XCTAssertThrowsError(try PairInfo(wifiPair(code: invalidCode)), invalidCode)
        }
        for invalidPin in ["", String(repeating: "a", count: 63), String(repeating: "g", count: 64)] {
            XCTAssertThrowsError(try PairInfo(wifiPair(fingerprint: invalidPin)))
        }
        for invalidNode in ["ab", String(repeating: "a", count: 41), "bad/node", "bad node", ""] {
            XCTAssertThrowsError(try PairInfo(wifiPair(node: invalidNode)), invalidNode)
        }
        for name in ["h", "o", "fp", "n"] {
            let duplicate = name == "h" ? "https%3A%2F%2Fother.example" : "other"
            XCTAssertThrowsError(try PairInfo(wifiPair() + "&\(name)=\(duplicate)"))
        }
    }

    func testWifiEndpointPersistenceContainsNoPairingSecrets() throws {
        let pair = try PairInfo(wifiPair(bootstrap: true))
        let endpoint = try XCTUnwrap(pair.wifi?.endpoint)
        let data = try JSONEncoder().encode(endpoint)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
        XCTAssertEqual(Set(object.keys), Set(["url", "pinnedSPKI", "pcNode"]))
        XCTAssertNil(object["code"])
        XCTAssertNil(object["pair_token"])
        XCTAssertNil(object["k"])
        XCTAssertNil(object["a"])
        XCTAssertEqual(try JSONDecoder().decode(WifiEndpoint.self, from: data), endpoint)
    }

    func testWifiSnapshotHeadersDigestAndInternalSequence() throws {
        let ciphertext = Data([0, 1, 2, 3, 254, 255])
        let digest = SHA256.hash(data: ciphertext).map { String(format: "%02x", $0) }.joined()
        let headers = try WifiSnapshotHeaders(node: "pc-node_1", sequence: "7", sha256: digest.uppercased())
        XCTAssertEqual(headers.sha256, digest)
        XCTAssertNoThrow(try headers.validateCiphertext(ciphertext))
        XCTAssertThrowsError(try headers.validateCiphertext(Data([0, 1, 2, 3, 254, 254])))
        XCTAssertThrowsError(try headers.validateCiphertext(ciphertext, maxBytes: 5))
        XCTAssertThrowsError(try headers.validateCiphertext(Data()))

        let stamp = try headers.stamp(for: snapshot(), expectedNode: "pc-node_1")
        XCTAssertEqual(stamp.nodeID, "pc-node_1")
        XCTAssertEqual(stamp.sequence, 7)
        XCTAssertThrowsError(try headers.stamp(for: snapshot(), expectedNode: "other-pc"))
        XCTAssertThrowsError(try headers.stamp(for: snapshot(seq: 8), expectedNode: "pc-node_1"))
        XCTAssertThrowsError(try headers.stamp(for: snapshot(node: "other-pc"), expectedNode: "pc-node_1"))
        XCTAssertThrowsError(try headers.stamp(for: snapshot(v: 1), expectedNode: "pc-node_1"))

        XCTAssertThrowsError(try WifiSnapshotHeaders(node: nil, sequence: "7", sha256: digest))
        XCTAssertThrowsError(try WifiSnapshotHeaders(node: "pc-node_1", sequence: nil, sha256: digest))
        XCTAssertThrowsError(try WifiSnapshotHeaders(node: "pc-node_1", sequence: "07", sha256: digest))
        XCTAssertThrowsError(try WifiSnapshotHeaders(node: "pc-node_1", sequence: "0", sha256: digest))
        XCTAssertThrowsError(try WifiSnapshotHeaders(node: "pc-node_1", sequence: "7", sha256: nil))
    }

    func testOutboxCreatesCanonicalLowercaseUUIDsWithoutMutatingRetry() throws {
        let file = outboxFile()
        let outbox = RelayOutbox(file: file)
        let entry = try outbox.enqueueEdit(table: "cases", gid: "c1", values: ["status": "new"],
                                           delete: false, node: "ios1", key: key())
        let packet = try XCTUnwrap(outbox.packet())
        for value in [entry.eid, packet.id, packet.idempotencyKey] {
            XCTAssertEqual(UUID(uuidString: value)?.uuidString.lowercased(), value)
        }

        // Новые пакеты совместимы со строгим Python UUID; persisted retry остаётся byte-for-byte тем же.
        let retry = try XCTUnwrap(RelayOutbox(file: file).packet())
        XCTAssertEqual(retry, packet)
        XCTAssertEqual(try WifiPacketPolicy.journalBody(for: retry), try WifiPacketPolicy.journalBody(for: packet))
    }

    func testWifiJournalBodyAndResponseAreStrictAndBaseSeqDoesNotMove() throws {
        let file = outboxFile()
        let outbox = RelayOutbox(file: file)
        _ = try outbox.enqueueEdit(table: "cases", gid: "c1", values: ["notes": "первый"],
                                   delete: false, node: "ios1", key: key())
        let relayPacket = try XCTUnwrap(outbox.packet())
        try outbox.acknowledge(packetID: relayPacket.id, nextCursor: 41)
        XCTAssertEqual(outbox.baseSeq, 41)

        let queued = try outbox.enqueueEdit(table: "cases", gid: "c2", values: ["notes": "второй"],
                                            delete: false, node: "ios1", key: key())
        _ = try outbox.enqueueEdit(table: "cases", gid: "c3", values: ["notes": "третий"],
                                   delete: false, node: "ios1", key: key())
        let packet = try XCTUnwrap(outbox.packet())
        XCTAssertEqual(packet.baseSeq, 41)
        let frozenWifiBody = try WifiPacketPolicy.journalBody(for: packet)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: frozenWifiBody) as? [String: Any])
        XCTAssertEqual(Set(object.keys), Set(["entries"]))
        XCTAssertNil(object["node_id"])
        XCTAssertNil(object["base_seq"])
        let entries = try XCTUnwrap(object["entries"] as? [[String: Any]])
        XCTAssertEqual(entries.count, 1)
        XCTAssertEqual(entries[0]["entry_id"] as? String, queued.eid)
        XCTAssertEqual(entries[0]["data"] as? String, queued.data)
        XCTAssertEqual(packet.idempotencyKey, packet.id)

        let restored = RelayOutbox(file: file)
        let retry = try XCTUnwrap(restored.packet())
        XCTAssertEqual(retry, packet)
        XCTAssertEqual(try WifiPacketPolicy.journalBody(for: retry), frozenWifiBody)
        let nextQ = restored.nextQ
        let accepted = Data("{\"accepted\":[\"\(packet.entry.eid)\"],\"duplicates\":[]}".utf8)
        XCTAssertEqual(try WifiPacketPolicy.journalResult(data: accepted, packet: retry),
                       .journal(entryID: packet.entry.eid))
        // Сетевой ACK не затрагивает PendingEdit; здесь проверяется только transport outbox.
        try restored.acknowledge(packetID: retry.id, nextCursor: retry.baseSeq)
        XCTAssertEqual(restored.baseSeq, 41)
        XCTAssertEqual(restored.nextQ, nextQ)
        let following = try XCTUnwrap(restored.packet())
        XCTAssertEqual(following.baseSeq, 41)
        XCTAssertEqual(following.entry.q, packet.entry.q + 1)

        let duplicate = Data("{\"accepted\":[],\"duplicates\":[\"\(packet.entry.eid)\"]}".utf8)
        XCTAssertEqual(try WifiPacketPolicy.journalResult(data: duplicate, packet: packet),
                       .journal(entryID: packet.entry.eid))
        for invalid in [
            "{\"accepted\":[],\"duplicates\":[]}",
            "{\"accepted\":[\"\(packet.entry.eid)\"],\"duplicates\":[\"\(packet.entry.eid)\"]}",
            "{\"accepted\":[\"\(packet.entry.eid)\",\"\(packet.entry.eid)\"],\"duplicates\":[]}",
            "{\"accepted\":[\"unknown\"],\"duplicates\":[]}",
        ] {
            XCTAssertThrowsError(try WifiPacketPolicy.journalResult(data: Data(invalid.utf8), packet: packet))
        }
    }

    func testWifiCommandBodyResponseAndAcknowledgePreserveJournalCounters() throws {
        let file = outboxFile()
        let outbox = RelayOutbox(file: file)
        _ = try outbox.enqueueEdit(table: "cases", gid: "c1", values: ["status": "new"],
                                   delete: false, node: "ios1", key: key())
        let journal = try XCTUnwrap(outbox.packet())
        try outbox.acknowledge(packetID: journal.id, nextCursor: 9)
        let nextQ = outbox.nextQ

        let commandID = newGid()
        let command = try outbox.enqueueCommand(commandID: commandID, kind: "check_all", args: "{}",
                                                node: "ios1", key: key())
        XCTAssertEqual(command.q, 0)
        let packet = try XCTUnwrap(outbox.packet())
        XCTAssertEqual(packet.baseSeq, 9)
        XCTAssertEqual(packet.idempotencyKey, commandID)
        let body = try WifiPacketPolicy.commandBody(for: packet)
        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(Set(object.keys), Set(["command_id", "entry"]))
        XCTAssertEqual(object["command_id"] as? String, commandID)
        XCTAssertEqual(object["entry"] as? String, command.data)
        XCTAssertNil(object["node_id"])
        XCTAssertNil(object["base_seq"])

        let response = Data("{\"command_id\":\"\(commandID)\",\"duplicate\":true}".utf8)
        XCTAssertEqual(try WifiPacketPolicy.commandResult(data: response, packet: packet),
                       .command(commandID: commandID, duplicate: true))
        XCTAssertThrowsError(try WifiPacketPolicy.commandResult(
            data: Data("{\"command_id\":\"other\",\"duplicate\":false}".utf8), packet: packet))
        try outbox.acknowledge(packetID: packet.id, nextCursor: packet.baseSeq)
        XCTAssertEqual(outbox.baseSeq, 9)
        XCTAssertEqual(outbox.nextQ, nextQ)
        XCTAssertEqual(RelayOutbox(file: file).baseSeq, 9)
    }
}
