import CryptoKit
import Foundation
import XCTest
@testable import CourtCore

private final class TelegramTestClock: @unchecked Sendable {
    private let lock = NSLock()
    private var time: TimeInterval
    private var delays: [TimeInterval] = []

    init(_ time: TimeInterval = 1_000) {
        self.time = time
    }

    func now() -> TimeInterval {
        lock.lock()
        defer { lock.unlock() }
        return time
    }

    func sleep(_ delay: TimeInterval) {
        lock.lock()
        defer { lock.unlock() }
        precondition(delay > 0)
        time += delay
        delays.append(delay)
    }

    func sleeps() -> [TimeInterval] {
        lock.lock()
        defer { lock.unlock() }
        return delays
    }
}

private struct TelegramUnsafeError: Error, CustomStringConvertible {
    var description: String { "bot-token secret ciphertext" }
}

private actor TelegramRecordingTransport: TelegramTransport {
    struct Item: Sendable {
        let chatID: String
        let name: String
        let data: Data
    }

    private(set) var items: [Item] = []
    private var nextError: TelegramTransportError?
    private var failsWithUnsafeError = false

    func sendDocument(chatID: String, name: String, data: Data) async throws {
        items.append(Item(chatID: chatID, name: name, data: data))
        if let error = nextError {
            nextError = nil
            throw error
        }
        if failsWithUnsafeError {
            failsWithUnsafeError = false
            throw TelegramUnsafeError()
        }
    }

    func failNext(_ error: TelegramTransportError) {
        nextError = error
    }

    func failNextUnsafeError() {
        failsWithUnsafeError = true
    }
}

private actor TelegramAcknowledgements {
    private(set) var values: [Int] = []
    private var shouldFail = false

    func record(_ value: Int) throws {
        if shouldFail {
            shouldFail = false
            throw CoreError.badData("disk full")
        }
        values.append(value)
    }

    func failNext() {
        shouldFail = true
    }
}

final class TelegramTests: XCTestCase {
    private let transferID = "123e4567-e89b-42d3-a456-426614174000"
    private let uploadID = "223e4567-e89b-42d3-a456-426614174001"
    private let secondTransferID = "323e4567-e89b-42d3-a456-426614174002"
    private let secondUploadID = "423e4567-e89b-42d3-a456-426614174003"

    private func transfer(_ payload: Data = Data("encrypted-snapshot".utf8),
                          kind: TelegramObjectKind = .snapshot,
                          uploadID: String? = nil,
                          transferID: String? = nil) throws -> TelegramTransfer {
        try TelegramTransfer(kind: kind, nodeID: "pc-node", uploadID: uploadID ?? self.uploadID,
                             payload: payload, transferID: transferID ?? self.transferID)
    }

    private func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    func testManifestHasStrictV2FieldsAndStableDocumentBytes() throws {
        let item = try transfer(transferID: transferID.uppercased())
        XCTAssertEqual(item.transferID, transferID.uppercased(), "исходный регистр не нормализуется")
        XCTAssertEqual(item.manifest.v, 2)
        XCTAssertEqual(item.manifest.kind, .snapshot)
        XCTAssertEqual(item.manifest.nodeID, "pc-node")
        XCTAssertEqual(item.manifest.uploadID, uploadID)
        XCTAssertEqual(item.manifest.size, item.payload.count)
        XCTAssertEqual(item.manifest.sha256, digest(item.payload))
        XCTAssertEqual(item.manifest.parts, 1)
        XCTAssertEqual(item.documentCount, 2)
        XCTAssertEqual(try item.document(0), try item.document(0))
        XCTAssertEqual(try item.document(1), try item.document(1))
        XCTAssertEqual(try item.document(0).name, "courtmon-\(transferID.uppercased()).json")
        XCTAssertEqual(try item.document(1).name, "courtmon-\(transferID.uppercased())-0001.bin")
        XCTAssertEqual(try item.document(1).data, item.payload)

        let object = try XCTUnwrap(JSONSerialization.jsonObject(with: item.manifestData) as? [String: Any])
        XCTAssertEqual(Set(object.keys), Set(["v", "kind", "node_id", "upload_id", "size", "sha256", "parts"]))
        XCTAssertNil(object["transfer_id"])
        XCTAssertNil(object["body"])
        XCTAssertEqual(try TelegramManifest.decode(item.manifestData,
                                                   expectedTransferID: transferID.uppercased()), item.manifest)
        XCTAssertThrowsError(try item.document(-1))
        XCTAssertThrowsError(try item.document(2))
    }

    func testManifestRejectsUnknownMissingAndNonCanonicalValues() throws {
        let item = try transfer()
        let good = try XCTUnwrap(JSONSerialization.jsonObject(with: item.manifestData) as? [String: Any])
        let patches: [[String: Any]] = [
            ["extra": 1], ["v": 1], ["v": true], ["kind": "text"],
            ["node_id": "bad node"], ["upload_id": "not-a-uuid"],
            ["upload_id": uploadID.replacingOccurrences(of: "-", with: "")],
            ["upload_id": "{\(uploadID)}"], ["size": 0], ["size": true],
            ["parts": 0], ["parts": 2], ["sha256": String(repeating: "A", count: 64)],
            ["sha256": "short"],
        ]
        for patch in patches {
            var changed = good
            patch.forEach { changed[$0.key] = $0.value }
            let data = try JSONSerialization.data(withJSONObject: changed)
            XCTAssertThrowsError(try TelegramManifest.decode(data), String(describing: patch))
        }
        for missing in good.keys {
            var changed = good
            changed.removeValue(forKey: missing)
            XCTAssertThrowsError(try TelegramManifest.decode(JSONSerialization.data(withJSONObject: changed)), missing)
        }
        XCTAssertThrowsError(try TelegramManifest.decode(Data()))
        XCTAssertThrowsError(try TelegramManifest.decode(Data("not-json".utf8)))
        XCTAssertThrowsError(try TelegramManifest.decode(item.manifestData, expectedTransferID: "not-a-uuid"))
        XCTAssertThrowsError(try transfer(uploadID: uploadID.replacingOccurrences(of: "-", with: "")))
    }

    func testObjectLargerThan45MiBUsesExactPartsAndAssembles() throws {
        let payload = Data(repeating: 0x5a, count: TelegramLimits.partSize + 2)
        let item = try transfer(payload)
        XCTAssertEqual(item.manifest.parts, 2)
        XCTAssertEqual(item.documentCount, 3)
        XCTAssertEqual(try item.document(1).data.count, TelegramLimits.partSize)
        XCTAssertEqual(try item.document(2).data.count, 2)
        var combined = Data()
        combined.append(try item.document(1).data)
        combined.append(try item.document(2).data)
        XCTAssertEqual(combined, payload)
        XCTAssertThrowsError(try item.document(3))

        let assembly = try TelegramAssembly(transferID: item.transferID, manifestData: item.manifestData)
        try assembly.addPart(2, data: item.document(2).data)
        XCTAssertThrowsError(try assembly.assemble(), "порядок доставки не заменяет полный набор")
        try assembly.addPart(1, data: item.document(1).data)
        XCTAssertEqual(try assembly.assemble(), payload)
    }

    func testPacketConversionPreservesSealedEntryAndRelayIdentity() throws {
        let eid = "523e4567-e89b-42d3-a456-426614174004"
        let entry = RelayQueuedEntry(q: 7, eid: eid, ts: 1_800_000_000_000, n: "ios1",
                                     data: "sealed-journal-entry", commandID: nil)
        let body = Data("trusted relay body must not be rebuilt".utf8)
        let packet = RelayPacket(id: uploadID, kind: .journal, entry: entry, baseSeq: 6, body: body)
        let original = packet
        let journal = try TelegramPacketPolicy.transfer(for: packet, transferID: transferID)
        XCTAssertEqual(packet, original)
        XCTAssertEqual(journal.manifest.kind, .journal)
        XCTAssertEqual(journal.manifest.uploadID, packet.id)
        XCTAssertEqual(journal.manifest.nodeID, "ios1")
        XCTAssertEqual(journal.payload, Data("sealed-journal-entry\n".utf8))
        XCTAssertEqual(packet.body, body)
        XCTAssertEqual(packet.entry.data, "sealed-journal-entry")
        XCTAssertEqual(packet.entry.eid, eid)
        XCTAssertEqual(packet.entry.q, 7)
        XCTAssertEqual(packet.baseSeq, 6)

        let commandID = String(repeating: "ab", count: 16)
        let commandEntry = RelayQueuedEntry(q: 0, eid: eid, ts: entry.ts, n: "ios1",
                                            data: "sealed-command-entry", commandID: commandID)
        let commandPacket = RelayPacket(id: secondUploadID, kind: .command, entry: commandEntry,
                                        baseSeq: 6, body: body)
        let command = try TelegramPacketPolicy.transfer(for: commandPacket, transferID: secondTransferID)
        XCTAssertEqual(command.manifest.kind, .command)
        XCTAssertEqual(command.manifest.uploadID, commandID)
        XCTAssertEqual(command.payload, Data("sealed-command-entry".utf8))
        XCTAssertEqual(commandPacket, RelayPacket(id: secondUploadID, kind: .command, entry: commandEntry,
                                                  baseSeq: 6, body: body))

        var invalidEntry = entry
        invalidEntry.eid = uploadID.replacingOccurrences(of: "-", with: "")
        let invalid = RelayPacket(id: uploadID, kind: .journal, entry: invalidEntry, baseSeq: 6, body: body)
        XCTAssertThrowsError(try TelegramPacketPolicy.transfer(for: invalid))
    }

    func testAssemblyRejectsMissingExtraConflictDigestAndExpires() throws {
        let item = try transfer(Data("complete-ciphertext".utf8))
        let start = Date(timeIntervalSince1970: 1_000)
        let assembly = try TelegramAssembly(transferID: item.transferID,
                                            manifestData: item.manifestData, now: start)
        XCTAssertThrowsError(try assembly.assemble())
        XCTAssertTrue(try assembly.addPart(1, data: item.payload, now: start.addingTimeInterval(1)))
        XCTAssertFalse(try assembly.addPart(1, data: item.payload, now: start.addingTimeInterval(2)))
        XCTAssertFalse(try assembly.addManifest(item.manifestData, now: start.addingTimeInterval(3)))
        XCTAssertEqual(try assembly.assemble(), item.payload)
        XCTAssertThrowsError(try assembly.addPart(1, data: Data("different-ciphertext".utf8)))
        XCTAssertThrowsError(try assembly.addPart(2, data: Data("extra".utf8)))
        XCTAssertThrowsError(try assembly.addManifest(Data("{}".utf8)))
        XCTAssertThrowsError(try assembly.addPart(1, data: Data("short".utf8)))

        let badManifest = try TelegramManifest(kind: .snapshot, nodeID: "pc-node", uploadID: uploadID,
                                               size: item.payload.count, sha256: String(repeating: "0", count: 64),
                                               parts: 1)
        let damaged = try TelegramAssembly(transferID: item.transferID,
                                           manifestData: badManifest.encoded(), now: start)
        try damaged.addPart(1, data: item.payload)
        XCTAssertThrowsError(try damaged.assemble())

        let old = try TelegramAssembly(transferID: item.transferID,
                                       manifestData: item.manifestData, now: start)
        let fresh = try TelegramAssembly(transferID: secondTransferID,
                                         manifestData: item.manifestData, now: start)
        try fresh.addManifest(item.manifestData, now: start.addingTimeInterval(1_000))
        var assemblies = ["old": old, "fresh": fresh]
        XCTAssertEqual(TelegramAssembly.cleanup(&assemblies,
                                                now: start.addingTimeInterval(TelegramLimits.retention + 1)), 1)
        XCTAssertEqual(Set(assemblies.keys), Set(["fresh"]))
    }

    func testPacerOneDocumentPerSecondAndTwentyPerMinute() async throws {
        let clock = TelegramTestClock()
        let pacer = TelegramPacer(clock: { clock.now() }, sleeper: { delay in clock.sleep(delay) })
        for _ in 0..<22 { try await pacer.wait() }
        let times = await pacer.sendTimes
        XCTAssertTrue(zip(times, times.dropFirst()).allSatisfy { pair in pair.1 - pair.0 >= 1 })
        XCTAssertLessThanOrEqual(times.count, TelegramLimits.documentsPerMinute)
        XCTAssertTrue(clock.sleeps().contains { $0 >= 40 })
        let nextDelay = await pacer.currentDelay()
        XCTAssertGreaterThanOrEqual(nextDelay, 0)
    }

    func testSenderPersistsEveryNextDocumentBeforeFollowingNetworkSend() async throws {
        let first = try transfer()
        let second = try transfer(uploadID: secondUploadID, transferID: secondTransferID)
        let transport = TelegramRecordingTransport()
        let acknowledgements = TelegramAcknowledgements()
        let clock = TelegramTestClock()
        let pacer = TelegramPacer(clock: { clock.now() }, sleeper: { delay in clock.sleep(delay) })
        let sender = TelegramSender(transport: transport, pacer: pacer, chatID: "private-chat")
        let acknowledge: @Sendable (Int) async throws -> Void = { next in
            try await acknowledgements.record(next)
        }

        let manifest = await sender.send(first, maxDocuments: 1, acknowledge: acknowledge)
        XCTAssertEqual(manifest.sent, 1)
        XCTAssertEqual(manifest.nextDocument, 1)
        XCTAssertFalse(manifest.complete)
        XCTAssertNil(manifest.failure)
        let part = await sender.send(first, startAt: manifest.nextDocument,
                                     maxDocuments: 1, acknowledge: acknowledge)
        XCTAssertTrue(part.complete)
        let nextTransfer = await sender.send(second, maxDocuments: 2, acknowledge: acknowledge)
        XCTAssertTrue(nextTransfer.complete)

        let sent = await transport.items
        let expected = [try first.document(0), try first.document(1),
                        try second.document(0), try second.document(1)]
        XCTAssertEqual(sent.map(\.name), expected.map(\.name))
        XCTAssertEqual(sent.map(\.data), expected.map(\.data))
        XCTAssertTrue(sent.allSatisfy { $0.chatID == "private-chat" })
        let acknowledged = await acknowledgements.values
        XCTAssertEqual(acknowledged, [1, 2, 1, 2])
    }

    func testLostResponseAndPersistenceFailureRepeatSameDocument() async throws {
        let item = try transfer()
        let transport = TelegramRecordingTransport()
        let clock = TelegramTestClock()
        let pacer = TelegramPacer(clock: { clock.now() }, sleeper: { delay in clock.sleep(delay) })
        let sender = TelegramSender(transport: transport, pacer: pacer, chatID: "private-chat")
        await transport.failNext(TelegramTransportError(.networkError))
        let failed = await sender.send(item)
        XCTAssertEqual(failed.sent, 0)
        XCTAssertEqual(failed.nextDocument, 0)
        XCTAssertEqual(failed.failure?.code, .networkError)
        XCTAssertEqual(failed.failure?.nextDocument, 0)
        XCTAssertGreaterThanOrEqual(failed.failure?.retryAfter ?? 0, 1)

        let recovered = await sender.send(item, startAt: failed.nextDocument, maxDocuments: 1)
        XCTAssertEqual(recovered.nextDocument, 1)
        var sent = await transport.items
        XCTAssertEqual(sent.count, 2)
        XCTAssertEqual(sent[0].name, try item.document(0).name)
        XCTAssertEqual(sent[0].data, try item.document(0).data)
        XCTAssertEqual(sent[1].name, sent[0].name)
        XCTAssertEqual(sent[1].data, sent[0].data)

        let acknowledgements = TelegramAcknowledgements()
        await acknowledgements.failNext()
        let second = try transfer(uploadID: secondUploadID, transferID: secondTransferID)
        let failedAck = await sender.send(second, maxDocuments: 1,
                                          acknowledge: { next in try await acknowledgements.record(next) })
        XCTAssertEqual(failedAck.failure?.code, .persistenceError)
        XCTAssertEqual(failedAck.nextDocument, 0)
        _ = await sender.send(second, startAt: failedAck.nextDocument, maxDocuments: 1,
                              acknowledge: { next in try await acknowledgements.record(next) })
        sent = await transport.items
        XCTAssertEqual(sent[2].name, sent[3].name)
        XCTAssertEqual(sent[2].data, sent[3].data)
    }

    func testRetryAfterUsesServerAndLocalMaximumWithoutLeakingDescriptions() async throws {
        let item = try transfer()
        let transport = TelegramRecordingTransport()
        let clock = TelegramTestClock()
        let pacer = TelegramPacer(clock: { clock.now() }, sleeper: { delay in clock.sleep(delay) })
        let sender = TelegramSender(transport: transport, pacer: pacer, chatID: "private-chat")
        await transport.failNext(TelegramTransportError(.rateLimited, retryAfter: 17))
        let limited = await sender.send(item)
        XCTAssertEqual(limited.failure?.code, .rateLimited)
        XCTAssertEqual(limited.failure?.retryAfter, 17)
        XCTAssertEqual(limited.failure?.nextDocument, 0)
        XCTAssertEqual(limited.sent, 0)

        await transport.failNext(TelegramTransportError(.unauthorized, temporary: false))
        let denied = await sender.send(item)
        XCTAssertEqual(denied.failure?.code, .unauthorized)
        XCTAssertNil(denied.failure?.retryAfter)
        XCTAssertFalse(denied.failure?.temporary ?? true)

        await transport.failNextUnsafeError()
        let unknown = await sender.send(item)
        XCTAssertEqual(unknown.failure?.code, .transportError)
        XCTAssertEqual(unknown.failure?.nextDocument, 0)
        let diagnostic = String(describing: unknown.failure)
        XCTAssertFalse(diagnostic.contains("bot-token"))
        XCTAssertFalse(diagnostic.contains("ciphertext"))
    }
}
