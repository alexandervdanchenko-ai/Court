import XCTest
@testable import CourtCore

final class RelayCoreTests: XCTestCase {
    private let encodedKey = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"

    private func key() throws -> SyncKey { try SyncKey(pairCode: encodedKey) }

    private func outboxFile() -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent("relay-tests-\(UUID().uuidString)")
            .appendingPathComponent("outbox.json")
    }

    func testPairV2PercentDecodingAndLegacyFields() throws {
        let code = "courtmon://pair?v=2&k=\(encodedKey)&r=https%3A%2F%2Frelay.example%3A8443%2Froot&a=firm%2Fkey%3D&g=legacy123&t=token%2Bpart"
        let pair = try PairInfo(code)
        XCTAssertEqual(pair.version, 2)
        XCTAssertEqual(pair.key.raw, Data(0..<32))
        XCTAssertEqual(pair.relay?.absoluteString, "https://relay.example:8443/root")
        XCTAssertEqual(pair.activationKey, "firm/key=")
        XCTAssertEqual(pair.gist, "legacy123")
        XCTAssertEqual(pair.token, "token+part")

        XCTAssertThrowsError(try PairInfo(code.replacingOccurrences(of: "https%3A%2F%2F", with: "http%3A%2F%2F")))
        for duplicate in ["k=\(encodedKey)", "r=https%3A%2F%2Fother.example", "a=other", "v=2"] {
            XCTAssertThrowsError(try PairInfo(code + "&" + duplicate), "повторный security-critical query key должен отклоняться")
        }
        let legacy = try PairInfo("courtmon://pair?k=\(encodedKey)&g=abc&t=github_pat_x%2Fy")
        XCTAssertEqual(legacy.version, 1)
        XCTAssertNil(legacy.relay)
        XCTAssertEqual(legacy.gist, "abc")
        XCTAssertEqual(legacy.token, "github_pat_x/y")
    }

    func testOutboxPacketSurvivesRestartByteForByteAndDoesNotReuseQ() throws {
        let file = outboxFile()
        let outbox = RelayOutbox(file: file)
        let first = try outbox.enqueueEdit(table: "cases", gid: "case1", values: ["notes": "один"],
                                           delete: false, node: "ios1", key: key())
        let frozen = try XCTUnwrap(outbox.packet())
        let second = try outbox.enqueueEdit(table: "cases", gid: "case2", values: ["notes": "два"],
                                            delete: false, node: "ios1", key: key())
        XCTAssertGreaterThan(second.q, first.q)
        XCTAssertEqual(try outbox.packet(), frozen, "новая правка не должна мутировать отправленный пакет")

        let restored = RelayOutbox(file: file)
        let retry = try XCTUnwrap(restored.packet())
        XCTAssertEqual(retry.id, frozen.id)
        XCTAssertEqual(retry.body, frozen.body)
        XCTAssertEqual(retry.idempotencyKey, frozen.idempotencyKey)
        XCTAssertEqual(retry.baseSeq, 0)

        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: retry.body) as? [String: Any])
        XCTAssertEqual(body["node_id"] as? String, "ios1")
        XCTAssertEqual((body["base_seq"] as? NSNumber)?.int64Value, 0)
        let entries = try XCTUnwrap(body["entries"] as? [[String: Any]])
        XCTAssertEqual(entries.count, 1)
        XCTAssertEqual(entries[0]["entry_id"] as? String, first.eid)
        let clear = try key().readJournalLine(first.data)
        XCTAssertEqual((clear["q"] as? NSNumber)?.int64Value, first.q)
        XCTAssertEqual(clear["eid"] as? String, first.eid)
        XCTAssertEqual(clear["n"] as? String, "ios1")
        XCTAssertNotNil(UUID(uuidString: first.eid))

        // journal_base_mismatch просто не вызывает acknowledge: ни packet, ни base_seq не меняются.
        XCTAssertEqual(try RelayOutbox(file: file).packet(), frozen)
        try restored.acknowledge(packetID: frozen.id, nextCursor: 1)
        let next = try XCTUnwrap(restored.packet())
        XCTAssertEqual(next.baseSeq, 1)
        XCTAssertEqual(next.entry.q, second.q)
        XCTAssertNotEqual(next.id, frozen.id)
        XCTAssertGreaterThan(RelayOutbox(file: file).nextQ, second.q)
    }

    func testCommandDoesNotConsumeJournalQOrAdvanceBaseSeq() throws {
        let file = outboxFile()
        let outbox = RelayOutbox(file: file)
        let edit = try outbox.enqueueEdit(table: "cases", gid: "c1", values: ["status": "new"],
                                          delete: false, node: "ios1", key: key())
        XCTAssertEqual(edit.q, 1)
        let editPacket = try XCTUnwrap(outbox.packet())
        try outbox.acknowledge(packetID: editPacket.id, nextCursor: 1)
        XCTAssertEqual(outbox.baseSeq, 1)

        let nextJournalQ = outbox.nextQ
        let commandID = newGid()
        let command = try outbox.enqueueCommand(commandID: commandID, kind: "check_all", args: "{}",
                                                node: "ios1", key: key())
        XCTAssertEqual(command.q, 0)
        XCTAssertEqual(outbox.nextQ, nextJournalQ, "команда не расходует q обычного журнала")
        let secondEdit = try outbox.enqueueEdit(table: "cases", gid: "c2", values: ["status": "done"],
                                                delete: false, node: "ios1", key: key())
        XCTAssertEqual(secondEdit.q, 2)

        let packet = try XCTUnwrap(outbox.packet())
        XCTAssertEqual(packet.kind, .command)
        XCTAssertEqual(packet.baseSeq, 1)
        XCTAssertEqual(packet.idempotencyKey, commandID)
        XCTAssertTrue(RelayOutbox.validCommandID(commandID))
        XCTAssertFalse(RelayOutbox.validCommandID("bad/id"))
        XCTAssertFalse(RelayOutbox.validCommandID(String(repeating: "a", count: 81)))

        let body = try XCTUnwrap(JSONSerialization.jsonObject(with: packet.body) as? [String: Any])
        XCTAssertEqual(body["command_id"] as? String, commandID)
        XCTAssertNil(body["entries"])
        XCTAssertNil(body["base_seq"])
        let clear = try key().readJournalLine(command.data)
        XCTAssertEqual(clear["t"] as? String, "remote_commands")
        XCTAssertEqual(clear["g"] as? String, commandID)
        XCTAssertEqual(clear["status"] as? String, "new")
        XCTAssertEqual(clear["n"] as? String, "ios1")
        XCTAssertEqual(clear["eid"] as? String, command.eid)
        XCTAssertEqual((clear["q"] as? NSNumber)?.int64Value, 0,
                       "q=0 — явный non-journal маркер, не выделенный из последовательности обычного журнала")

        // Смешанный порядок command(q=0), edit(q=2) валиден и переживает перезапуск.
        let restored = RelayOutbox(file: file)
        XCTAssertEqual(try restored.packet()?.body, packet.body)
        try restored.acknowledge(packetID: packet.id, nextCursor: 77)
        XCTAssertEqual(restored.baseSeq, 1, "глобальный command seq=77 не меняет journal baseSeq")
        let next = try XCTUnwrap(restored.packet())
        XCTAssertEqual(next.kind, .journal)
        XCTAssertEqual(next.entry.q, 2)
        XCTAssertEqual(next.baseSeq, 1)
        let nextBody = try XCTUnwrap(JSONSerialization.jsonObject(with: next.body) as? [String: Any])
        XCTAssertEqual((nextBody["base_seq"] as? NSNumber)?.int64Value, 1)
    }

    func testResetClearsSealedQueueButPreservesAuthorCounters() throws {
        let file = outboxFile()
        let outbox = RelayOutbox(file: file)
        _ = try outbox.enqueueEdit(table: "cases", gid: "c1", values: ["notes": "один"],
                                   delete: false, node: "ios1", key: key())
        let packet = try XCTUnwrap(outbox.packet())
        try outbox.acknowledge(packetID: packet.id, nextCursor: 1)
        _ = try outbox.enqueueEdit(table: "cases", gid: "c2", values: ["notes": "два"],
                                   delete: false, node: "ios1", key: key())

        try outbox.reset()
        XCTAssertEqual(outbox.count, 0)
        XCTAssertNil(outbox.activePacket)
        XCTAssertEqual(outbox.baseSeq, 1)
        XCTAssertEqual(outbox.nextQ, 3)
        let restored = RelayOutbox(file: file)
        XCTAssertEqual(restored.count, 0)
        XCTAssertEqual(restored.baseSeq, 1)
        let next = try restored.enqueueEdit(table: "cases", gid: "c3", values: ["notes": "три"],
                                            delete: false, node: "ios1", key: key())
        XCTAssertEqual(next.q, 3, "отключение не должно разрешать повторное использование q того же автора")
    }

    func testRelaySnapshotValidationAndPerAuthorAntiRollback() throws {
        let snapshot = try snapshotJSON(v: 2, node: "pc-a", seq: 5, generatedUTC: 1_700_000_000)
        let stamp = try RelaySnapshotPolicy.stamp(for: snapshot, envelopeNode: "pc-a")
        XCTAssertEqual(stamp.sequence, 5)
        XCTAssertEqual(snapshot.relay_peers?["ios1"], 4)
        XCTAssertTrue(RelaySnapshotPolicy.admits(stamp, highWater: 4))
        XCTAssertFalse(RelaySnapshotPolicy.admits(stamp, highWater: 5))
        XCTAssertFalse(RelaySnapshotPolicy.admits(stamp, highWater: 6))

        let newer = RelaySnapshotStamp(nodeID: "pc-a", sequence: 6, generatedUTC: 1_600_000_000)
        XCTAssertTrue(RelaySnapshotPolicy.preferred(newer, over: stamp), "seq важнее generated_utc внутри одного автора")
        let otherAuthor = RelaySnapshotStamp(nodeID: "pc-b", sequence: 1, generatedUTC: 1_800_000_000)
        XCTAssertTrue(RelaySnapshotPolicy.preferred(otherAuthor, over: newer))
        XCTAssertThrowsError(try RelaySnapshotPolicy.stamp(for: snapshot, envelopeNode: "pc-b"))
        XCTAssertThrowsError(try RelaySnapshotPolicy.stamp(
            for: snapshotJSON(v: 1, node: "pc-a", seq: 6, generatedUTC: 1_700_000_001), envelopeNode: "pc-a"))
        XCTAssertThrowsError(try RelaySnapshotPolicy.stamp(
            for: snapshotJSON(v: 2, node: "pc-a", seq: 0, generatedUTC: 1_700_000_001), envelopeNode: "pc-a"))
    }

    func testGeneratedUTCMillisecondsProduceKnownDate() {
        // 2023-11-14 22:13:20.250 UTC.
        let stamp = RelaySnapshotStamp(nodeID: "pc-a", sequence: 1, generatedUTC: 1_700_000_000_250)
        XCTAssertEqual(stamp.generatedDate.timeIntervalSince1970, 1_700_000_000.250, accuracy: 0.000_001)
    }

    func testHeartbeatMatchesPCShapeAndUsesUnixSeconds() throws {
        let now = Date(timeIntervalSince1970: 1_700_000_000.999)
        let sealed = try RelayHeartbeat.sealed(node: "ios1", version: "3.4.5", now: now, key: key())
        let encrypted = try XCTUnwrap(Data(base64Encoded: sealed))
        let plaintext = try key().open(encrypted)
        let heartbeat = try XCTUnwrap(JSONSerialization.jsonObject(with: plaintext) as? [String: Any])
        XCTAssertEqual(heartbeat["node"] as? String, "ios1")
        XCTAssertEqual(heartbeat["name"] as? String, "iPhone")
        XCTAssertEqual((heartbeat["ts"] as? NSNumber)?.int64Value, 1_700_000_000)
        XCTAssertEqual((heartbeat["started"] as? NSNumber)?.int64Value, 1_700_000_000)
        XCTAssertEqual(heartbeat["bot"] as? Bool, false)
        XCTAssertTrue(heartbeat["bot_since"] is NSNull)
        XCTAssertEqual(heartbeat["version"] as? String, "3.4.5")
        XCTAssertNil(heartbeat["node_id"])
        XCTAssertNil(heartbeat["install_id"])
        XCTAssertNil(heartbeat["role_nonce"])
    }

    func testPhonePrimaryHeartbeatCarriesVerifiedRoleIdentity() throws {
        let role = RelayHeartbeatRole(nonce: "role-nonce", primary: "phone-install",
                                      backup: ["pc-backup"], host: "phone-install")
        let sealed = try RelayHeartbeat.sealed(
            node: "ios1", version: "3.4.5", now: Date(timeIntervalSince1970: 1_700_000_000),
            key: key(), installID: "phone-install", device: "phone", role: role)
        let plaintext = try key().open(try XCTUnwrap(Data(base64Encoded: sealed)))
        let heartbeat = try XCTUnwrap(JSONSerialization.jsonObject(with: plaintext) as? [String: Any])
        XCTAssertEqual(heartbeat["install_id"] as? String, "phone-install")
        XCTAssertEqual(heartbeat["device"] as? String, "phone")
        XCTAssertEqual(heartbeat["role_nonce"] as? String, "role-nonce")
        XCTAssertEqual(heartbeat["role_primary"] as? String, "phone-install")
        XCTAssertEqual(heartbeat["role_backup"] as? [String], ["pc-backup"])
        XCTAssertEqual(heartbeat["role_host"] as? String, "phone-install")
    }

    func testNonPrimaryPhoneDoesNotClaimRoleHost() throws {
        let role = RelayHeartbeatRole(nonce: "role-nonce", primary: "pc-primary", backup: ["phone-install"])
        let sealed = try RelayHeartbeat.sealed(
            node: "ios1", version: "3.4.5", key: key(),
            installID: "phone-install", device: "phone", role: role)
        let plaintext = try key().open(try XCTUnwrap(Data(base64Encoded: sealed)))
        let heartbeat = try XCTUnwrap(JSONSerialization.jsonObject(with: plaintext) as? [String: Any])
        XCTAssertNil(heartbeat["role_host"])
        XCTAssertEqual(heartbeat["role_primary"] as? String, "pc-primary")
    }

    func testRelayPendingPolicyRequiresValidV2Snapshot() throws {
        var v2 = try snapshotJSON(v: 2, node: "pc-a", seq: 8, generatedUTC: 1_700_000_000_000)
        let stamp = try RelaySnapshotPolicy.stamp(for: v2, envelopeNode: "pc-a")
        XCTAssertTrue(RelayPendingPolicy.shouldPruneEdit(snapshot: v2, stamp: stamp, node: "ios1", q: 4))
        XCTAssertFalse(RelayPendingPolicy.shouldPruneEdit(snapshot: v2, stamp: stamp, node: "ios1", q: 5))
        XCTAssertFalse(RelayPendingPolicy.shouldPruneCommand(snapshot: v2, stamp: stamp, commandID: "cmd-1"),
                       "relay_peers сам по себе не подтверждает команду")
        v2.commands = [Snapshot.Command(g: "cmd-1", kind: "check_all")]
        XCTAssertTrue(RelayPendingPolicy.shouldPruneCommand(snapshot: v2, stamp: stamp, commandID: "cmd-1"))

        var v1 = try snapshotJSON(v: 1, node: "pc-a", seq: 9, generatedUTC: 1_700_000_001_000)
        v1.commands = [Snapshot.Command(g: "cmd-1", kind: "check_all")]
        XCTAssertFalse(RelayPendingPolicy.shouldPruneEdit(snapshot: v1, stamp: nil, node: "ios1", q: 1))
        XCTAssertFalse(RelayPendingPolicy.shouldPruneCommand(snapshot: v1, stamp: nil, commandID: "cmd-1"))
    }

    func testEncryptedV2SnapshotRoundTripAndStrictBase64() throws {
        let json = Data("{\"v\":2,\"generated\":\"2026-10-05 10:40\",\"generated_utc\":1791192000123,\"snapshot_seq\":7,\"node\":\"pc-a\",\"cases\":[]}".utf8)
        let compressed = try (json as NSData).compressed(using: .zlib) as Data
        let encrypted = try key().seal(compressed)
        let decoded = try decodeSnapshot(encrypted, key: key())
        XCTAssertEqual(decoded.node, "pc-a")
        XCTAssertEqual(decoded.snapshot_seq, 7)
        XCTAssertEqual(decoded.generated_utc, 1_791_192_000_123)

        let bytes = Data([0, 1, 2, 253, 254, 255])
        let base64 = bytes.base64EncodedString()
        XCTAssertEqual(try StrictBase64.decode(base64, maxBytes: bytes.count), bytes)
        XCTAssertThrowsError(try StrictBase64.decode(base64 + "\n", maxBytes: bytes.count))
        XCTAssertThrowsError(try StrictBase64.decode(base64, maxBytes: bytes.count - 1))
        XCTAssertThrowsError(try StrictBase64.decode("AA=A", maxBytes: 16))
    }

    func testPythonFixturesDecodeWithSwiftCore() throws {
        let manifestURL = pythonFixture("manifest.json")
        let rawManifest = try JSONSerialization.jsonObject(with: Data(contentsOf: manifestURL))
        let manifest = try XCTUnwrap(rawManifest as? [String: Any])
        let keyInfo = try XCTUnwrap(manifest["firm_key"] as? [String: Any])
        let pairKey = try XCTUnwrap(keyInfo["base64url"] as? String)
        let key = try SyncKey(pairCode: pairKey)

        let snapshotInfo = try XCTUnwrap(manifest["snapshot"] as? [String: Any])
        let snapshotName = try XCTUnwrap(snapshotInfo["file"] as? String)
        let snapshot = try decodeSnapshot(try Data(contentsOf: pythonFixture(snapshotName)), key: key)
        XCTAssertEqual(snapshot.v, 2)
        XCTAssertEqual(snapshot.node, "pc-fixture")
        XCTAssertEqual(snapshot.snapshot_seq, 7)
        XCTAssertEqual(snapshot.generated_utc, 1_767_225_600_000)
        XCTAssertEqual(snapshot.relay_peers?["iphone-fixture"], 1)
        XCTAssertEqual(snapshot.peers?["iphone-fixture"], 4096)

        let entryInfo = try XCTUnwrap(manifest["journal_entry"] as? [String: Any])
        let entryName = try XCTUnwrap(entryInfo["file"] as? String)
        let sealed = try String(contentsOf: pythonFixture(entryName), encoding: .ascii)
        let entry = try key.readJournalLine(sealed)
        XCTAssertEqual(entry["eid"] as? String, "123e4567-e89b-42d3-a456-426614174000")
        XCTAssertEqual((entry["q"] as? NSNumber)?.int64Value, 1)
        XCTAssertEqual(entry["n"] as? String, "iphone-fixture")
        XCTAssertEqual(entry["t"] as? String, "settings")
        let values = try XCTUnwrap(entry["v"] as? [String: Any])
        XCTAssertEqual(values["key"] as? String, "summary_time")
        XCTAssertEqual(values["value"] as? String, "09:30")
    }

    private func pythonFixture(_ name: String) -> URL {
        var root = URL(fileURLWithPath: #filePath)
        for _ in 0..<5 { root.deleteLastPathComponent() } // CourtCoreTests → корень репозитория
        return root.appendingPathComponent("tests/fixtures/mobile_relay").appendingPathComponent(name)
    }

    private func snapshotJSON(v: Int, node: String, seq: Int64, generatedUTC: Int64) throws -> Snapshot {
        let json: [String: Any] = ["v": v, "generated": "2026-10-05 10:40", "node": node,
                                   "snapshot_seq": seq, "generated_utc": generatedUTC,
                                   "relay_peers": ["ios1": 4], "cases": []]
        return try JSONDecoder().decode(Snapshot.self, from: JSONSerialization.data(withJSONObject: json))
    }
}
