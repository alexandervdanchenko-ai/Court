import CryptoKit
import Foundation

/// Транспортные ограничения едины с courtmon/telegram_sync.py. Здесь нет шифрования:
/// адаптер получает и передаёт только заранее подготовленный ciphertext.
public enum TelegramLimits {
    public static let version = 2
    public static let partSize = 45 * 1024 * 1024
    public static let maxObjectBytes = 64 * 1024 * 1024
    public static let maxParts = 8
    public static let maxManifestBytes = 16 * 1024
    public static let retention: TimeInterval = 24 * 60 * 60
    public static let documentInterval: TimeInterval = 1
    public static let documentsPerMinute = 20
}

public enum TelegramObjectKind: String, Codable, Sendable {
    case snapshot
    case journal
    case command
}

private enum TelegramValidation {
    static func uuid(_ value: String) -> Bool {
        guard let parsed = UUID(uuidString: value) else { return false }
        // Сохраняем исходный регистр, но запрещаем hex без дефисов и фигурные скобки.
        return parsed.uuidString.caseInsensitiveCompare(value) == .orderedSame
    }

    static func objectID(_ value: String, kind: TelegramObjectKind) -> Bool {
        if kind == .command, value.utf8.count == 32,
           value.utf8.allSatisfy({ (48...57).contains($0) || (97...102).contains($0) }) {
            return true
        }
        return uuid(value)
    }

    static func digest(_ value: String) -> Bool {
        value.utf8.count == 64 && value.utf8.allSatisfy {
            (48...57).contains($0) || (97...102).contains($0)
        }
    }
}

private struct TelegramAnyCodingKey: CodingKey {
    var stringValue: String
    var intValue: Int?

    init?(stringValue: String) {
        self.stringValue = stringValue
        intValue = nil
    }

    init?(intValue: Int) {
        stringValue = String(intValue)
        self.intValue = intValue
    }
}

public struct TelegramManifest: Codable, Equatable, Sendable {
    public let v: Int
    public let kind: TelegramObjectKind
    public let nodeID: String
    public let uploadID: String
    public let size: Int
    public let sha256: String
    public let parts: Int

    private enum CodingKeys: String, CodingKey {
        case v
        case kind
        case nodeID = "node_id"
        case uploadID = "upload_id"
        case size
        case sha256
        case parts
    }

    public init(v: Int = TelegramLimits.version, kind: TelegramObjectKind, nodeID: String,
                uploadID: String, size: Int, sha256: String, parts: Int) throws {
        guard v == TelegramLimits.version, PairInfo.validNode(nodeID),
              TelegramValidation.objectID(uploadID, kind: kind),
              size > 0, size <= TelegramLimits.maxObjectBytes,
              parts > 0, parts <= TelegramLimits.maxParts,
              parts == (size + TelegramLimits.partSize - 1) / TelegramLimits.partSize,
              TelegramValidation.digest(sha256) else {
            throw CoreError.badData("Telegram manifest")
        }
        self.v = v
        self.kind = kind
        self.nodeID = nodeID
        self.uploadID = uploadID
        self.size = size
        self.sha256 = sha256
        self.parts = parts
    }

    public init(from decoder: Decoder) throws {
        let allKeys = try decoder.container(keyedBy: TelegramAnyCodingKey.self)
        let expected: Set<String> = ["v", "kind", "node_id", "upload_id", "size", "sha256", "parts"]
        guard Set(allKeys.allKeys.map(\.stringValue)) == expected else {
            throw CoreError.badData("поля Telegram manifest")
        }
        let values = try decoder.container(keyedBy: CodingKeys.self)
        try self.init(v: values.decode(Int.self, forKey: .v),
                      kind: values.decode(TelegramObjectKind.self, forKey: .kind),
                      nodeID: values.decode(String.self, forKey: .nodeID),
                      uploadID: values.decode(String.self, forKey: .uploadID),
                      size: values.decode(Int.self, forKey: .size),
                      sha256: values.decode(String.self, forKey: .sha256),
                      parts: values.decode(Int.self, forKey: .parts))
    }

    public func encoded() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(self)
    }

    public static func decode(_ data: Data, expectedTransferID: String? = nil) throws -> TelegramManifest {
        guard !data.isEmpty, data.count <= TelegramLimits.maxManifestBytes else {
            throw CoreError.badData("размер Telegram manifest")
        }
        if let expectedTransferID = expectedTransferID,
           !TelegramValidation.uuid(expectedTransferID) {
            throw CoreError.badData("Telegram transfer_id")
        }
        do {
            return try JSONDecoder().decode(TelegramManifest.self, from: data)
        } catch {
            throw CoreError.badData("формат Telegram manifest")
        }
    }
}

public struct TelegramDocument: Equatable, Sendable {
    public let name: String
    public let data: Data

    public init(name: String, data: Data) {
        self.name = name
        self.data = data
    }
}

/// Неизменяемый объект. Повторный document(index) всегда возвращает прежние имя и bytes.
public struct TelegramTransfer: Equatable, Sendable {
    public let transferID: String
    public let manifest: TelegramManifest
    public let manifestData: Data
    public let payload: Data

    public init(kind: TelegramObjectKind, nodeID: String, uploadID: String, payload: Data,
                transferID: String = UUID().uuidString.lowercased()) throws {
        guard TelegramValidation.uuid(transferID), !payload.isEmpty,
              payload.count <= TelegramLimits.maxObjectBytes else {
            throw CoreError.badData("Telegram transfer")
        }
        let digest = SHA256.hash(data: payload).map { String(format: "%02x", $0) }.joined()
        let parts = (payload.count + TelegramLimits.partSize - 1) / TelegramLimits.partSize
        let manifest = try TelegramManifest(kind: kind, nodeID: nodeID, uploadID: uploadID,
                                            size: payload.count, sha256: digest, parts: parts)
        self.transferID = transferID
        self.manifest = manifest
        manifestData = try manifest.encoded()
        self.payload = payload
    }

    public var documentCount: Int { manifest.parts + 1 }

    /// 0 — manifest, 1...parts — части исходного объекта без перешифрования.
    public func document(_ index: Int) throws -> TelegramDocument {
        guard index >= 0, index <= manifest.parts else {
            throw CoreError.badData("номер Telegram-документа")
        }
        if index == 0 {
            return TelegramDocument(name: "courtmon-\(transferID).json", data: manifestData)
        }
        let start = (index - 1) * TelegramLimits.partSize
        let end = min(payload.count, start + TelegramLimits.partSize)
        let name = String(format: "courtmon-%@-%04d.bin", transferID, index)
        return TelegramDocument(name: name, data: payload.subdata(in: start..<end))
    }
}

/// Перенос RelayPacket не меняет body, eid, q, baseSeq или sealed entry.
public enum TelegramPacketPolicy {
    public static func transfer(for packet: RelayPacket,
                                transferID: String = UUID().uuidString.lowercased()) throws -> TelegramTransfer {
        guard TelegramValidation.uuid(packet.id), TelegramValidation.uuid(packet.entry.eid),
              packet.baseSeq >= 0, !packet.entry.data.isEmpty else {
            throw CoreError.badData("Telegram relay packet")
        }
        switch packet.kind {
        case .journal:
            guard packet.entry.commandID == nil, packet.entry.q > 0,
                  packet.idempotencyKey == packet.id,
                  packet.entry.data.utf8.count <= 1024 * 1024 else {
                throw CoreError.badData("Telegram journal packet")
            }
            let jsonl = Data((packet.entry.data + "\n").utf8)
            return try TelegramTransfer(kind: .journal, nodeID: packet.entry.n, uploadID: packet.id,
                                        payload: jsonl, transferID: transferID)
        case .command:
            guard packet.entry.q == 0, let commandID = packet.entry.commandID,
                  RelayOutbox.validCommandID(commandID), packet.idempotencyKey == commandID,
                  packet.entry.data.utf8.count <= 256 * 1024 else {
                throw CoreError.badData("Telegram command packet")
            }
            return try TelegramTransfer(kind: .command, nodeID: packet.entry.n, uploadID: commandID,
                                        payload: Data(packet.entry.data.utf8), transferID: transferID)
        }
    }
}

/// Сборка одного transfer_id в памяти для простых сценариев; production использует TelegramIncomingStore.
public final class TelegramAssembly {
    public let transferID: String
    public let manifestData: Data
    public let manifest: TelegramManifest
    public private(set) var createdAt: Date
    public private(set) var updatedAt: Date
    private var parts: [Int: Data] = [:]

    public init(transferID: String, manifestData: Data, now: Date = Date()) throws {
        guard TelegramValidation.uuid(transferID) else { throw CoreError.badData("Telegram transfer_id") }
        self.transferID = transferID
        self.manifestData = manifestData
        manifest = try TelegramManifest.decode(manifestData, expectedTransferID: transferID)
        createdAt = now
        updatedAt = now
    }

    @discardableResult
    public func addManifest(_ data: Data, now: Date = Date()) throws -> Bool {
        guard data == manifestData else { throw CoreError.badData("конфликт Telegram manifest") }
        updatedAt = now
        return false
    }

    @discardableResult
    public func addPart(_ index: Int, data: Data, now: Date = Date()) throws -> Bool {
        guard index >= 1, index <= manifest.parts else {
            throw CoreError.badData("лишняя часть Telegram-объекта")
        }
        let expected = min(TelegramLimits.partSize,
                           manifest.size - (index - 1) * TelegramLimits.partSize)
        guard data.count == expected else { throw CoreError.badData("размер части Telegram") }
        if let previous = parts[index] {
            guard previous == data else { throw CoreError.badData("конфликт части Telegram") }
            return false
        }
        parts[index] = data
        updatedAt = now
        return true
    }

    public func assemble() throws -> Data {
        guard parts.count == manifest.parts,
              (1...manifest.parts).allSatisfy({ parts[$0] != nil }) else {
            throw CoreError.badData("неполный Telegram-объект")
        }
        var result = Data()
        result.reserveCapacity(manifest.size)
        for index in 1...manifest.parts {
            guard let part = parts[index] else { throw CoreError.badData("неполный Telegram-объект") }
            result.append(part)
        }
        let digest = SHA256.hash(data: result).map { String(format: "%02x", $0) }.joined()
        guard result.count == manifest.size, digest == manifest.sha256 else {
            throw CoreError.badData("SHA-256 Telegram-объекта")
        }
        return result
    }

    @discardableResult
    public static func cleanup(_ assemblies: inout [String: TelegramAssembly],
                               now: Date = Date()) -> Int {
        let expired = assemblies.filter { now.timeIntervalSince($0.value.updatedAt) > TelegramLimits.retention }
            .map(\.key)
        for key in expired { assemblies.removeValue(forKey: key) }
        return expired.count
    }
}

/// Нативный Bot API/TDLib connection не раскрывает ядру токены или описания ошибок; протокол TDLib реализован отдельно.
public protocol TelegramTransport: Sendable {
    func sendDocument(chatID: String, name: String, data: Data) async throws
}

public enum TelegramErrorCode: String, Equatable, Sendable {
    case networkError = "network_error"
    case proxyError = "proxy_error"
    case timeout
    case temporarilyUnavailable = "temporarily_unavailable"
    case rateLimited = "rate_limited"
    case invalidResponse = "invalid_response"
    case payloadTooLarge = "payload_too_large"
    case unauthorized
    case accessDenied = "access_denied"
    case licenseLocked = "license_locked"
    case transportError = "transport_error"
    case invalidDocument = "invalid_document"
    case persistenceError = "persistence_error"
    case pacingError = "pacing_error"
    case cancelled
    case busy
}

public struct TelegramTransportError: Error, Equatable, Sendable {
    public let code: TelegramErrorCode
    public let retryAfter: TimeInterval?
    public let temporary: Bool

    public init(_ code: TelegramErrorCode, retryAfter: TimeInterval? = nil, temporary: Bool = true) {
        self.code = code
        if let retryAfter = retryAfter, retryAfter.isFinite, retryAfter >= 0 {
            self.retryAfter = retryAfter
        } else {
            self.retryAfter = nil
        }
        self.temporary = temporary
    }
}

/// История отправок живёт между вызовами; historyFile дополнительно сохраняет слоты атомарно до сети.
public actor TelegramPacer {
    private let clock: @Sendable () -> TimeInterval
    private let sleeper: @Sendable (TimeInterval) async throws -> Void
    private let historyFile: URL?
    private var events: [TimeInterval] = []

    public init(clock: @escaping @Sendable () -> TimeInterval = { Date().timeIntervalSince1970 },
                sleeper: @escaping @Sendable (TimeInterval) async throws -> Void = { delay in
                    try await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
                }) {
        self.clock = clock
        self.sleeper = sleeper
        historyFile = nil
    }

    /// История слотов сохраняется до сети. После crash pacing может стать только строже, но не чаще.
    public init(historyFile: URL,
                clock: @escaping @Sendable () -> TimeInterval = { Date().timeIntervalSince1970 },
                sleeper: @escaping @Sendable (TimeInterval) async throws -> Void = { delay in
                    try await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
                }) throws {
        self.clock = clock
        self.sleeper = sleeper
        self.historyFile = historyFile
        if FileManager.default.fileExists(atPath: historyFile.path) {
            let saved = try JSONDecoder().decode([TimeInterval].self,
                                                 from: try telegramReadLimited(historyFile, maxBytes: 64 * 1024))
            guard saved.count <= TelegramLimits.documentsPerMinute,
                  saved.allSatisfy({ $0.isFinite && $0 >= 0 }) else {
                throw CoreError.badData("история Telegram pacing")
            }
            events = saved
        }
    }

    public var sendTimes: [TimeInterval] { events }

    public func currentDelay() -> TimeInterval {
        let now = clock()
        events.removeAll { now - $0 >= 60 }
        var delay: TimeInterval = 0
        if let last = events.last {
            delay = max(delay, TelegramLimits.documentInterval - (now - last))
        }
        if events.count >= TelegramLimits.documentsPerMinute, let first = events.first {
            delay = max(delay, 60 - (now - first))
        }
        return max(0, delay)
    }

    /// Слот резервируется до сети: после crash повтор будет консервативным, а не более частым.
    @discardableResult
    public func wait() async throws -> TimeInterval {
        var waited: TimeInterval = 0
        while true {
            let delay = currentDelay()
            if delay <= 0 {
                events.append(clock())
                do {
                    try persistHistory()
                } catch {
                    events.removeLast()
                    throw error
                }
                return waited
            }
            try await sleeper(delay)
            waited += delay
        }
    }

    private func persistHistory() throws {
        guard let historyFile = historyFile else { return }
        let data = try JSONEncoder().encode(events)
        try telegramAtomicWrite(data, to: historyFile)
    }
}

public struct TelegramSendFailure: Error, Equatable, Sendable {
    public let code: TelegramErrorCode
    public let nextDocument: Int
    public let retryAfter: TimeInterval?
    public let temporary: Bool

    init(code: TelegramErrorCode, nextDocument: Int, retryAfter: TimeInterval?, temporary: Bool) {
        self.code = code
        self.nextDocument = nextDocument
        self.retryAfter = retryAfter
        self.temporary = temporary
    }

    init(transportError: Error, nextDocument: Int, localDelay: TimeInterval) {
        self.nextDocument = nextDocument
        if let error = transportError as? TelegramTransportError {
            code = error.code
            temporary = error.temporary
            let serverDelay = error.retryAfter ?? 0
            retryAfter = error.temporary ? max(1, max(localDelay, serverDelay)) : nil
        } else {
            // Не переносим localizedDescription, response body, token или ciphertext наружу.
            code = transportError is CancellationError ? .cancelled : .transportError
            temporary = !(transportError is CancellationError)
            retryAfter = temporary ? max(1, localDelay) : nil
        }
    }
}

public struct TelegramSendResult: Equatable, Sendable {
    public let sent: Int
    public let nextDocument: Int
    public let complete: Bool
    public let failure: TelegramSendFailure?

    init(sent: Int, nextDocument: Int, complete: Bool, failure: TelegramSendFailure? = nil) {
        self.sent = sent
        self.nextDocument = nextDocument
        self.complete = complete
        self.failure = failure
    }
}

/// Один активный transfer и один документ за раз. Acknowledge обязан атомарно сохранить nextDocument;
/// следующая сетевая отправка не начинается, пока это сохранение не завершено.
public actor TelegramSender {
    private let transport: any TelegramTransport
    private let pacer: TelegramPacer
    private let chatID: String
    private var busy = false

    public init(transport: any TelegramTransport, pacer: TelegramPacer, chatID: String) {
        self.transport = transport
        self.pacer = pacer
        self.chatID = chatID
    }

    public func send(_ transfer: TelegramTransfer, startAt: Int = 0, maxDocuments: Int = 20,
                     acknowledge: @escaping @Sendable (Int) async throws -> Void = { _ in }) async -> TelegramSendResult {
        guard !busy else {
            return TelegramSendResult(sent: 0, nextDocument: startAt, complete: false,
                                      failure: TelegramSendFailure(code: .busy, nextDocument: startAt,
                                                                   retryAfter: 1, temporary: true))
        }
        guard startAt >= 0, startAt <= transfer.documentCount, maxDocuments >= 0 else {
            return TelegramSendResult(sent: 0, nextDocument: startAt, complete: false,
                                      failure: TelegramSendFailure(code: .invalidDocument, nextDocument: startAt,
                                                                   retryAfter: nil, temporary: false))
        }
        busy = true
        defer { busy = false }
        var sent = 0
        var next = startAt
        while sent < maxDocuments, next < transfer.documentCount {
            let document: TelegramDocument
            do {
                document = try transfer.document(next)
                try await pacer.wait()
            } catch {
                let code: TelegramErrorCode = error is CancellationError ? .cancelled : .pacingError
                return TelegramSendResult(sent: sent, nextDocument: next, complete: false,
                                          failure: TelegramSendFailure(code: code, nextDocument: next,
                                                                       retryAfter: nil, temporary: false))
            }
            do {
                try await transport.sendDocument(chatID: chatID, name: document.name, data: document.data)
            } catch {
                let localDelay = await pacer.currentDelay()
                let failure = TelegramSendFailure(transportError: error, nextDocument: next,
                                                  localDelay: localDelay)
                return TelegramSendResult(sent: sent, nextDocument: next, complete: false, failure: failure)
            }
            do {
                // При потере HTTP ACK или ошибке сохранения next не продвинут: retry повторит тот же document.
                try await acknowledge(next + 1)
            } catch {
                let delay = await pacer.currentDelay()
                return TelegramSendResult(sent: sent, nextDocument: next, complete: false,
                                          failure: TelegramSendFailure(code: .persistenceError, nextDocument: next,
                                                                       retryAfter: max(1, delay), temporary: true))
            }
            sent += 1
            next += 1
        }
        return TelegramSendResult(sent: sent, nextDocument: next,
                                  complete: next == transfer.documentCount)
    }
}
