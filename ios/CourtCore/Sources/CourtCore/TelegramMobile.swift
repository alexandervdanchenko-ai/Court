import CryptoKit
import Foundation

// Внутренние имена и UUID строго ограничены: внешний document name никогда не становится произвольным путём.
enum TelegramMobileValidation {
    static func uuid(_ value: String) -> Bool {
        guard let parsed = UUID(uuidString: value) else { return false }
        return parsed.uuidString.caseInsensitiveCompare(value) == .orderedSame
    }
}

func telegramProtect(_ url: URL) throws {
#if os(iOS)
    try FileManager.default.setAttributes(
        [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication],
        ofItemAtPath: url.path)
#endif
}

func telegramAtomicWrite(_ data: Data, to url: URL) throws {
    try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
    try data.write(to: url, options: [.atomic])
    try telegramProtect(url)
}

func telegramReadLimited(_ url: URL, maxBytes: Int) throws -> Data {
    let attributes = try FileManager.default.attributesOfItem(atPath: url.path)
    guard let size = (attributes[.size] as? NSNumber)?.int64Value,
          size >= 0, size <= Int64(maxBytes) else {
        throw CoreError.badData("размер локального Telegram-файла")
    }
    let handle = try FileHandle(forReadingFrom: url)
    defer { try? handle.close() }
    let data = try handle.read(upToCount: maxBytes + 1) ?? Data()
    guard data.count <= maxBytes else { throw CoreError.badData("размер локального Telegram-файла") }
    return data
}

/// Постоянный входящий staging телефона. Здесь находятся только manifest и ciphertext, но не ключ фирмы.
/// Один экземпляр владеет одной папкой; NSRecursiveLock сериализует применение и загрузку частей.
public final class TelegramIncomingStore: @unchecked Sendable {
    private struct Record: Codable {
        var manifestData: Data?
        var createdAt: Date
        var updatedAt: Date
        var rejected = false
        var applied = false
    }

    private let root: URL
    private let lock = NSRecursiveLock()

    public init(directory: URL) throws {
        root = directory
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        try telegramProtect(root)
    }

    private func locked<T>(_ body: () throws -> T) rethrows -> T {
        lock.lock()
        defer { lock.unlock() }
        return try body()
    }

    private func directory(_ transferID: String) -> URL {
        root.appendingPathComponent(transferID, isDirectory: true)
    }

    private func stateFile(_ transferID: String) -> URL {
        directory(transferID).appendingPathComponent("state.json")
    }

    private func partsDirectory(_ transferID: String) -> URL {
        directory(transferID).appendingPathComponent("parts", isDirectory: true)
    }

    private func partFile(_ transferID: String, _ index: Int) -> URL {
        partsDirectory(transferID).appendingPathComponent(String(format: "%04d.bin", index))
    }

    private func load(_ transferID: String) throws -> Record? {
        guard TelegramMobileValidation.uuid(transferID) else { throw CoreError.badData("Telegram transfer_id") }
        let file = stateFile(transferID)
        guard FileManager.default.fileExists(atPath: file.path) else { return nil }
        let record = try JSONDecoder().decode(Record.self, from: try telegramReadLimited(file, maxBytes: 64 * 1024))
        if let manifestData = record.manifestData {
            _ = try TelegramManifest.decode(manifestData, expectedTransferID: transferID)
        } else if record.applied {
            throw CoreError.badData("подтверждение Telegram без manifest")
        }
        guard !record.rejected || !record.applied else { throw CoreError.badData("состояние Telegram staging") }
        return record
    }

    private func save(_ record: Record, transferID: String) throws {
        let data = try JSONEncoder().encode(record)
        try telegramAtomicWrite(data, to: stateFile(transferID))
        try telegramProtect(directory(transferID))
    }

    private func expectedPartSize(_ manifest: TelegramManifest, _ index: Int) throws -> Int {
        guard index >= 1, index <= manifest.parts else {
            throw CoreError.badData("лишняя часть Telegram-объекта")
        }
        return min(TelegramLimits.partSize, manifest.size - (index - 1) * TelegramLimits.partSize)
    }

    private func reject(_ transferID: String, previous: Record?, manifestData: Data? = nil,
                        now: Date) throws {
        var record = previous ?? Record(manifestData: nil, createdAt: now, updatedAt: now)
        record.manifestData = manifestData ?? record.manifestData
        record.updatedAt = now
        record.rejected = true
        try save(record, transferID: transferID)
    }

    /// Часть может прийти до manifest: сохраняем её с общим лимитом, точный размер проверим после manifest.
    @discardableResult
    public func addPart(transferID: String, index: Int, data: Data, now: Date = Date()) throws -> Bool {
        try locked {
            guard TelegramMobileValidation.uuid(transferID), index >= 1, index <= TelegramLimits.maxParts,
                  !data.isEmpty, data.count <= TelegramLimits.partSize else {
                throw CoreError.badData("часть Telegram-объекта")
            }
            var record = try load(transferID) ?? Record(manifestData: nil, createdAt: now, updatedAt: now)
            if record.applied { return false }
            if record.rejected { throw CoreError.badData("отклонённый Telegram-объект") }
            if let manifestData = record.manifestData {
                let manifest = try TelegramManifest.decode(manifestData, expectedTransferID: transferID)
                let expectedSize = try expectedPartSize(manifest, index)
                guard data.count == expectedSize else {
                    try reject(transferID, previous: record, now: now)
                    throw CoreError.badData("размер части Telegram")
                }
            }
            let file = partFile(transferID, index)
            if FileManager.default.fileExists(atPath: file.path) {
                let previous = try telegramReadLimited(file, maxBytes: TelegramLimits.partSize)
                guard previous == data else {
                    try reject(transferID, previous: record, now: now)
                    throw CoreError.badData("конфликт части Telegram")
                }
                record.updatedAt = now
                try save(record, transferID: transferID)
                return false
            }
            try telegramAtomicWrite(data, to: file)
            try telegramProtect(partsDirectory(transferID))
            record.updatedAt = now
            try save(record, transferID: transferID)
            return true
        }
    }

    @discardableResult
    public func addManifest(transferID: String, data: Data, now: Date = Date()) throws -> Bool {
        try locked {
            let manifest = try TelegramManifest.decode(data, expectedTransferID: transferID)
            var record = try load(transferID) ?? Record(manifestData: nil, createdAt: now, updatedAt: now)
            if record.rejected { throw CoreError.badData("отклонённый Telegram-объект") }
            if let previous = record.manifestData {
                guard previous == data else { throw CoreError.badData("конфликт Telegram manifest") }
                record.updatedAt = now
                if !record.applied { try save(record, transferID: transferID) }
                return false
            }
            do {
                let folder = partsDirectory(transferID)
                let files = try FileManager.default.contentsOfDirectory(
                    at: folder, includingPropertiesForKeys: nil)
                for file in files where file.lastPathComponent.hasSuffix(".bin") {
                    let name = file.lastPathComponent
                    guard let index = Int(name.dropLast(4)),
                          name == String(format: "%04d.bin", index),
                          index >= 1, index <= manifest.parts else {
                        throw CoreError.badData("лишняя часть Telegram-объекта")
                    }
                    let part = try telegramReadLimited(file, maxBytes: TelegramLimits.partSize)
                    let expectedSize = try expectedPartSize(manifest, index)
                    guard part.count == expectedSize else {
                        throw CoreError.badData("размер части Telegram")
                    }
                }
            } catch {
                if !FileManager.default.fileExists(atPath: partsDirectory(transferID).path) {
                    // Папки ещё нет — это обычный manifest без ранее полученных частей.
                } else {
                    try reject(transferID, previous: record, manifestData: data, now: now)
                    throw error
                }
            }
            record.manifestData = data
            record.updatedAt = now
            try save(record, transferID: transferID)
            return true
        }
    }

    public func manifest(for transferID: String) throws -> TelegramManifest? {
        try locked {
            guard let data = try load(transferID)?.manifestData else { return nil }
            return try TelegramManifest.decode(data, expectedTransferID: transferID)
        }
    }

    /// nil означает неполный набор или уже применённый receipt. Повреждение полного набора — ошибка, а не nil.
    public func payload(transferID: String) throws -> Data? {
        try locked { try payloadLocked(transferID: transferID) }
    }

    private func payloadLocked(transferID: String) throws -> Data? {
        guard let record = try load(transferID) else { return nil }
        if record.applied { return nil }
        if record.rejected { throw CoreError.badData("отклонённый Telegram-объект") }
        guard let manifestData = record.manifestData else { return nil }
        let manifest = try TelegramManifest.decode(manifestData, expectedTransferID: transferID)
        guard (1...manifest.parts).allSatisfy({
            FileManager.default.fileExists(atPath: partFile(transferID, $0).path)
        }) else { return nil }
        var result = Data()
        result.reserveCapacity(manifest.size)
        for index in 1...manifest.parts {
            let data = try telegramReadLimited(partFile(transferID, index), maxBytes: TelegramLimits.partSize)
            let expectedSize = try expectedPartSize(manifest, index)
            guard data.count == expectedSize else {
                throw CoreError.badData("размер части Telegram")
            }
            result.append(data)
        }
        let digest = SHA256.hash(data: result).map { String(format: "%02x", $0) }.joined()
        guard result.count == manifest.size, digest == manifest.sha256 else {
            throw CoreError.badData("SHA-256 Telegram-объекта")
        }
        return result
    }

    /// apply обязан использовать общие eid/high-water/dedup. Если процесс погиб между apply и receipt,
    /// повтор безопасен; успешная запись receipt исключает обычное повторное применение после restart.
    @discardableResult
    public func consume(transferID: String, now: Date = Date(),
                        apply: (Data) throws -> Void) throws -> Bool {
        try locked {
            guard var record = try load(transferID) else { return false }
            if record.applied { return false }
            guard let payload = try payloadLocked(transferID: transferID) else {
                throw CoreError.badData("неполный Telegram-объект")
            }
            try apply(payload)
            record.applied = true
            record.updatedAt = now
            try save(record, transferID: transferID)
            let appliedManifest = try manifest(forUnlocked: record, transferID: transferID)
            for index in 1...appliedManifest.parts {
                try? FileManager.default.removeItem(at: partFile(transferID, index))
            }
            return true
        }
    }

    private func manifest(forUnlocked record: Record, transferID: String) throws -> TelegramManifest {
        guard let data = record.manifestData else { throw CoreError.badData("Telegram manifest") }
        return try TelegramManifest.decode(data, expectedTransferID: transferID)
    }

    public func pendingTransfers() throws -> [String] {
        try locked {
            let files = try FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
            var result: [String] = []
            for file in files where TelegramMobileValidation.uuid(file.lastPathComponent) {
                if let record = try load(file.lastPathComponent), !record.applied, !record.rejected {
                    result.append(file.lastPathComponent)
                }
            }
            return result.sorted()
        }
    }

    /// Неполные и отклонённые наборы живут 24 часа. Пустой applied receipt хранится 30 суток против повторов.
    @discardableResult
    public func cleanup(now: Date = Date()) throws -> Int {
        try locked {
            let files = try FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
            var removed = 0
            for file in files where TelegramMobileValidation.uuid(file.lastPathComponent) {
                guard let record = try load(file.lastPathComponent) else { continue }
                let retention = record.applied ? TelegramLimits.retention * 30 : TelegramLimits.retention
                if now.timeIntervalSince(record.updatedAt) > retention {
                    try FileManager.default.removeItem(at: directory(file.lastPathComponent))
                    removed += 1
                }
            }
            return removed
        }
    }
}

public struct TelegramPreparedTransfer: Sendable {
    public let transfer: TelegramTransfer
    public let nextDocument: Int

    init(transfer: TelegramTransfer, nextDocument: Int) {
        self.transfer = transfer
        self.nextDocument = nextDocument
    }
}

/// Связывает persistent RelayPacket с неизменным Telegram transfer и позицией следующего документа.
public actor TelegramSendState {
    private struct State: Codable {
        var packetID: String
        var transferID: String
        var nextDocument: Int
        var documentCount: Int
    }

    private let file: URL
    private var state: State?
    private var damaged = false

    public init(file: URL) {
        self.file = file
        guard FileManager.default.fileExists(atPath: file.path) else { return }
        do {
            let decoded = try JSONDecoder().decode(State.self, from: try telegramReadLimited(file, maxBytes: 64 * 1024))
            guard TelegramMobileValidation.uuid(decoded.packetID),
                  TelegramMobileValidation.uuid(decoded.transferID),
                  decoded.nextDocument >= 0, decoded.nextDocument <= decoded.documentCount,
                  decoded.documentCount >= 2, decoded.documentCount <= TelegramLimits.maxParts + 1 else {
                throw CoreError.badData("Telegram send state")
            }
            state = decoded
        } catch {
            damaged = true
        }
    }

    public func prepare(packet: RelayPacket) throws -> TelegramPreparedTransfer {
        guard !damaged else { throw CoreError.badData("локальная очередь Telegram повреждена") }
        if let current = state, current.packetID != packet.id {
            guard current.nextDocument == current.documentCount else {
                throw CoreError.badData("попытка обойти голову Telegram-очереди")
            }
            try clearFile()
            state = nil
        }
        if let current = state {
            let transfer = try TelegramPacketPolicy.transfer(for: packet, transferID: current.transferID)
            guard current.documentCount == transfer.documentCount else {
                throw CoreError.badData("неизменность Telegram transfer")
            }
            return TelegramPreparedTransfer(transfer: transfer, nextDocument: current.nextDocument)
        }
        let transfer = try TelegramPacketPolicy.transfer(for: packet)
        let created = State(packetID: packet.id, transferID: transfer.transferID,
                            nextDocument: 0, documentCount: transfer.documentCount)
        try persist(created)
        state = created
        return TelegramPreparedTransfer(transfer: transfer, nextDocument: 0)
    }

    /// Вызывается только после ACK TDLib/Telegram и до следующего network send.
    public func acknowledge(packetID: String, nextDocument: Int, documentCount: Int) throws {
        guard !damaged, var current = state, current.packetID == packetID,
              current.documentCount == documentCount,
              nextDocument == current.nextDocument + 1, nextDocument <= documentCount else {
            throw CoreError.badData("подтверждение Telegram-документа")
        }
        current.nextDocument = nextDocument
        try persist(current)
        state = current
    }

    /// Вызывается после удаления packet из RelayOutbox. Crash до этого вызова лишь повторит уже завершённый ACK.
    public func finish(packetID: String) throws {
        guard !damaged, let current = state, current.packetID == packetID,
              current.nextDocument == current.documentCount else {
            throw CoreError.badData("завершение Telegram transfer")
        }
        try clearFile()
        state = nil
    }

    private func persist(_ state: State) throws {
        let data = try JSONEncoder().encode(state)
        try telegramAtomicWrite(data, to: file)
    }

    private func clearFile() throws {
        if FileManager.default.fileExists(atPath: file.path) {
            try FileManager.default.removeItem(at: file)
        }
    }
}
