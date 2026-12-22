import Foundation
import XCTest
@testable import CourtCore

private final class TelegramMobileClock: @unchecked Sendable {
    private let lock = NSLock()
    private var value: TimeInterval

    init(_ value: TimeInterval = 1_000) { self.value = value }

    func now() -> TimeInterval {
        lock.lock(); defer { lock.unlock() }
        return value
    }

    func sleep(_ delay: TimeInterval) {
        lock.lock(); defer { lock.unlock() }
        value += delay
    }
}

private actor TDLibMockConnection: TDLibJSONConnection {
    private let chatID: Int64
    private let ownerUserID: Int64
    private var updates: [Data] = []
    private(set) var requests: [Data] = []
    private(set) var updateCount = 0
    private(set) var downloadCount = 0
    private var localPath = ""
    private var sendError: (Int, String)?

    init(chatID: Int64 = 100, ownerUserID: Int64 = 200) {
        self.chatID = chatID
        self.ownerUserID = ownerUserID
    }

    func enqueue(_ update: Data) { updates.append(update) }
    func setDownload(path: String) { localPath = path }
    func failSend(code: Int, message: String) { sendError = (code, message) }

    func request(_ request: Data) async throws -> Data {
        requests.append(request)
        let object = try JSONSerialization.jsonObject(with: request) as? [String: Any] ?? [:]
        let extra = object["@extra"] as? String ?? ""
        let type = object["@type"] as? String ?? ""
        var response: [String: Any]
        switch type {
        case "getChat":
            response = ["@type": "chat", "id": chatID,
                        "type": ["@type": "chatTypePrivate", "user_id": ownerUserID]]
        case "sendMessage":
            if let sendError = sendError {
                response = ["@type": "error", "code": sendError.0, "message": sendError.1]
            } else {
                response = ["@type": "message", "id": 99,
                            "chat_id": tdlibInteger(object["chat_id"]) ?? chatID]
            }
        case "downloadFile":
            let size = (try? FileManager.default.attributesOfItem(atPath: localPath)[.size] as? NSNumber)?.int64Value ?? 0
            response = ["@type": "file", "id": Int(tdlibInteger(object["file_id"]) ?? 0),
                        "size": size, "expected_size": size,
                        "local": ["@type": "localFile", "path": localPath,
                                  "is_downloading_completed": true]]
            downloadCount += 1
        default:
            response = ["@type": "error", "code": 400, "message": "unexpected test request"]
        }
        response["@extra"] = extra
        return try JSONSerialization.data(withJSONObject: response)
    }

    func nextUpdate() async throws -> Data {
        guard !updates.isEmpty else { throw CancellationError() }
        updateCount += 1
        return updates.removeFirst()
    }
}

final class TelegramMobileTests: XCTestCase {
    private let transferID = "123e4567-e89b-42d3-a456-426614174000"
    private let uploadID = "223e4567-e89b-42d3-a456-426614174001"
    private let otherPacketID = "323e4567-e89b-42d3-a456-426614174002"

    private func directory(_ name: String) -> URL {
        FileManager.default.temporaryDirectory
            .appendingPathComponent("telegram-mobile-\(name)-\(UUID().uuidString)", isDirectory: true)
    }

    private func transfer(payload: Data = Data("encrypted-snapshot".utf8)) throws -> TelegramTransfer {
        try TelegramTransfer(kind: .snapshot, nodeID: "pc-node", uploadID: uploadID,
                             payload: payload, transferID: transferID)
    }

    private func json(_ object: [String: Any]) throws -> Data {
        try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
    }

    private func updateMessage(chatID: Int64 = 100, sender: Int64 = 200,
                               name: String, fileID: Int = 7, size: Int) throws -> Data {
        try json([
            "@type": "updateNewMessage",
            "message": [
                "id": 10, "chat_id": chatID, "is_outgoing": false,
                "sender_id": ["@type": "messageSenderUser", "user_id": sender],
                "content": ["@type": "messageDocument", "document": [
                    "file_name": name,
                    "document": ["@type": "file", "id": fileID, "size": size, "expected_size": size],
                ]],
            ],
        ])
    }

    func testIncomingStoreRestoresOutOfOrderPartAndConsumesOnlyOnce() throws {
        let root = directory("incoming")
        let item = try transfer()
        let start = Date(timeIntervalSince1970: 1_000)
        let store = try TelegramIncomingStore(directory: root)
        XCTAssertTrue(try store.addPart(transferID: transferID, index: 1, data: item.payload, now: start))
        XCTAssertNil(try store.payload(transferID: transferID))
        XCTAssertTrue(try store.addManifest(transferID: transferID, data: item.manifestData,
                                            now: start.addingTimeInterval(1)))
        XCTAssertFalse(try store.addManifest(transferID: transferID, data: item.manifestData))
        XCTAssertEqual(try store.payload(transferID: transferID), item.payload)
        XCTAssertEqual(try store.pendingTransfers(), [transferID])

        let restored = try TelegramIncomingStore(directory: root)
        var applied: [Data] = []
        XCTAssertTrue(try restored.consume(transferID: transferID) { applied.append($0) })
        XCTAssertEqual(applied, [item.payload])
        XCTAssertFalse(try restored.consume(transferID: transferID) { applied.append($0) })
        XCTAssertEqual(applied.count, 1)
        XCTAssertNil(try restored.payload(transferID: transferID))
        XCTAssertNotNil(try restored.manifest(for: transferID))
        XCTAssertEqual(try restored.pendingTransfers(), [])

        let restartedAfterApply = try TelegramIncomingStore(directory: root)
        XCTAssertFalse(try restartedAfterApply.consume(transferID: transferID) { applied.append($0) })
        XCTAssertEqual(applied.count, 1)
        XCTAssertEqual(try restartedAfterApply.cleanup(now: start.addingTimeInterval(TelegramLimits.retention + 1)), 0,
                       "applied receipt переживает обычный TTL неполного набора")
    }

    func testIncomingStoreRejectsConflictAndExpiresRejectedSet() throws {
        let root = directory("conflict")
        let item = try transfer()
        let start = Date(timeIntervalSince1970: 2_000)
        let store = try TelegramIncomingStore(directory: root)
        try store.addPart(transferID: transferID, index: 1, data: item.payload, now: start)
        XCTAssertFalse(try store.addPart(transferID: transferID, index: 1, data: item.payload, now: start))
        XCTAssertThrowsError(try store.addPart(transferID: transferID, index: 1,
                                               data: Data("different-ciphertext".utf8), now: start))
        XCTAssertThrowsError(try store.payload(transferID: transferID))
        XCTAssertThrowsError(try store.addManifest(transferID: transferID, data: item.manifestData, now: start))
        let restored = try TelegramIncomingStore(directory: root)
        XCTAssertEqual(try restored.pendingTransfers(), [])
        XCTAssertEqual(try restored.cleanup(now: start.addingTimeInterval(TelegramLimits.retention + 1)), 1)
        XCTAssertNil(try restored.manifest(for: transferID))
    }

    func testSendStateAndPacerRestoreTheirPersistentPositions() async throws {
        let root = directory("state")
        let stateFile = root.appendingPathComponent("send.json")
        let eid = "523e4567-e89b-42d3-a456-426614174004"
        let entry = RelayQueuedEntry(q: 1, eid: eid, ts: 1_800_000_000_000, n: "ios1",
                                     data: "sealed-journal-entry", commandID: nil)
        let packet = RelayPacket(id: uploadID, kind: .journal, entry: entry, baseSeq: 0, body: Data("body".utf8))
        let other = RelayPacket(id: otherPacketID, kind: .journal, entry: entry, baseSeq: 0, body: Data("body".utf8))
        let state = TelegramSendState(file: stateFile)
        let prepared = try await state.prepare(packet: packet)
        XCTAssertEqual(prepared.nextDocument, 0)
        try await state.acknowledge(packetID: packet.id, nextDocument: 1,
                                    documentCount: prepared.transfer.documentCount)

        let restored = TelegramSendState(file: stateFile)
        let retry = try await restored.prepare(packet: packet)
        XCTAssertEqual(retry.transfer.transferID, prepared.transfer.transferID)
        XCTAssertEqual(retry.nextDocument, 1)
        do {
            _ = try await restored.prepare(packet: other)
            XCTFail("нельзя обойти незавершённую голову очереди")
        } catch {}
        try await restored.acknowledge(packetID: packet.id, nextDocument: 2,
                                       documentCount: prepared.transfer.documentCount)
        try await restored.finish(packetID: packet.id)
        let next = try await restored.prepare(packet: other)
        XCTAssertEqual(next.nextDocument, 0)
        XCTAssertNotEqual(next.transfer.transferID, prepared.transfer.transferID)

        let clock = TelegramMobileClock()
        let pacingFile = root.appendingPathComponent("pacing.json")
        let pacer = try TelegramPacer(historyFile: pacingFile, clock: { clock.now() },
                                      sleeper: { delay in clock.sleep(delay) })
        try await pacer.wait()
        let restoredPacer = try TelegramPacer(historyFile: pacingFile, clock: { clock.now() },
                                              sleeper: { delay in clock.sleep(delay) })
        let delay = await restoredPacer.currentDelay()
        XCTAssertEqual(delay, 1)
        try await restoredPacer.wait()
        let history = try JSONDecoder().decode([TimeInterval].self, from: Data(contentsOf: pacingFile))
        XCTAssertEqual(history.count, 2)
        XCTAssertEqual(history[1] - history[0], 1)
    }

    func testTDLibSendUsesInputDocumentAndWaitsForFinalSuccess() async throws {
        let root = directory("tdlib-send")
        let item = try transfer()
        let document = try item.document(0)
        let connection = TDLibMockConnection()
        await connection.enqueue(try json([
            "@type": "updateMessageSendSucceeded", "old_message_id": 99,
            "message": ["@type": "message", "id": 1000, "chat_id": 100],
        ]))
        let store = try TelegramIncomingStore(directory: root.appendingPathComponent("incoming"))
        let adapter = try TDLibAdapter(connection: connection, chatID: 100, ownerUserID: 200,
                                       staging: store, outgoingDirectory: root.appendingPathComponent("outgoing"))
        try await adapter.sendDocument(chatID: "100", name: document.name, data: document.data)
        let consumed = await connection.updateCount
        XCTAssertEqual(consumed, 1, "первичный Message не считается финальным ACK")
        let rawRequests = await connection.requests
        let requests = try rawRequests.map { try JSONSerialization.jsonObject(with: $0) as? [String: Any] ?? [:] }
        XCTAssertEqual(requests.map { $0["@type"] as? String ?? "" }, ["getChat", "sendMessage"])
        let content = try XCTUnwrap(requests[1]["input_message_content"] as? [String: Any])
        XCTAssertEqual(content["@type"] as? String, "inputMessageDocument")
        let inputDocument = try XCTUnwrap(content["document"] as? [String: Any])
        XCTAssertEqual(inputDocument["@type"] as? String, "inputDocument")
        let inputFile = try XCTUnwrap(inputDocument["document"] as? [String: Any])
        XCTAssertEqual(inputFile["@type"] as? String, "inputFileLocal")
        let path = try XCTUnwrap(inputFile["path"] as? String)
        XCTAssertEqual(URL(fileURLWithPath: path).lastPathComponent, document.name)
        XCTAssertEqual(try Data(contentsOf: URL(fileURLWithPath: path)), document.data)
        XCTAssertNil(content["plaintext"])
    }

    func testTDLibReceivesOnlyBoundPrivateOwnerAndPersistsBothDocuments() async throws {
        let root = directory("tdlib-receive")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        let item = try transfer()
        let manifest = try item.document(0)
        let part = try item.document(1)
        let downloadManifest = root.appendingPathComponent("download.json")
        let downloadPart = root.appendingPathComponent("download.bin")
        try manifest.data.write(to: downloadManifest)
        try part.data.write(to: downloadPart)
        let connection = TDLibMockConnection()
        let store = try TelegramIncomingStore(directory: root.appendingPathComponent("incoming"))
        let adapter = try TDLibAdapter(connection: connection, chatID: 100, ownerUserID: 200,
                                       staging: store, outgoingDirectory: root.appendingPathComponent("outgoing"))

        await connection.enqueue(try updateMessage(chatID: 101, name: manifest.name, size: manifest.data.count))
        let foreign = try await adapter.receiveOnce()
        XCTAssertFalse(foreign)
        var downloads = await connection.downloadCount
        XCTAssertEqual(downloads, 0)

        await connection.setDownload(path: downloadManifest.path)
        await connection.enqueue(try updateMessage(name: manifest.name, size: manifest.data.count))
        let acceptedManifest = try await adapter.receiveOnce()
        XCTAssertTrue(acceptedManifest)
        await connection.setDownload(path: downloadPart.path)
        await connection.enqueue(try updateMessage(name: part.name, fileID: 8, size: part.data.count))
        let acceptedPart = try await adapter.receiveOnce()
        XCTAssertTrue(acceptedPart)
        downloads = await connection.downloadCount
        XCTAssertEqual(downloads, 2)
        XCTAssertEqual(try store.payload(transferID: transferID), item.payload)
        let restored = try TelegramIncomingStore(directory: root.appendingPathComponent("incoming"))
        XCTAssertEqual(try restored.payload(transferID: transferID), item.payload)
    }

    func testTDLibFailureKeepsRetryAfterAndDoesNotLeakServerMessage() async throws {
        let root = directory("tdlib-failure")
        let document = try transfer().document(0)
        let connection = TDLibMockConnection()
        await connection.enqueue(try json([
            "@type": "updateMessageSendFailed", "old_message_id": 99,
            "message": ["@type": "message", "id": 99, "chat_id": 100],
            "error": ["@type": "error", "code": 429,
                      "message": "bot-token FLOOD_WAIT_17 ciphertext"],
        ]))
        let store = try TelegramIncomingStore(directory: root.appendingPathComponent("incoming"))
        let adapter = try TDLibAdapter(connection: connection, chatID: 100, ownerUserID: 200,
                                       staging: store, outgoingDirectory: root.appendingPathComponent("outgoing"))
        do {
            try await adapter.sendDocument(chatID: "100", name: document.name, data: document.data)
            XCTFail("updateMessageSendFailed должен сохранить документ для retry")
        } catch let error as TelegramTransportError {
            XCTAssertEqual(error.code, .rateLimited)
            XCTAssertEqual(error.retryAfter, 17)
            let diagnostic = String(describing: error)
            XCTAssertFalse(diagnostic.contains("bot-token"))
            XCTAssertFalse(diagnostic.contains("ciphertext"))
        }
    }
}
