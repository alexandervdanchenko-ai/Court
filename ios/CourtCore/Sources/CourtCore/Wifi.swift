import CryptoKit
import Foundation

/// Обязательные транспортные поля локального Wi-Fi snapshot. Они проверяются до AES-GCM,
/// но окончательное доверие дают только совпадающие внутренние поля зашифрованного v2-снимка.
public struct WifiSnapshotHeaders: Equatable {
    public let node: String
    public let sequence: Int64
    public let sha256: String

    public init(node: String?, sequence: String?, sha256: String?) throws {
        guard let node = node, PairInfo.validNode(node),
              let sequenceText = sequence, let parsedSequence = Int64(sequenceText), parsedSequence > 0,
              String(parsedSequence) == sequenceText,
              let sha256 = sha256, PairInfo.validSPKIPin(sha256) != nil else {
            throw CoreError.badData("Wi-Fi snapshot headers")
        }
        self.node = node
        self.sequence = parsedSequence
        self.sha256 = sha256.lowercased()
    }

    public func validateCiphertext(_ data: Data, maxBytes: Int = 64 * 1024 * 1024) throws {
        guard !data.isEmpty, data.count <= maxBytes else { throw CoreError.badData("размер Wi-Fi снимка") }
        let digest = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        guard digest == sha256 else { throw CoreError.badData("SHA-256 Wi-Fi снимка") }
    }

    public func stamp(for snapshot: Snapshot, expectedNode: String) throws -> RelaySnapshotStamp {
        guard node == expectedNode else { throw CoreError.badData("неожиданный узел Wi-Fi снимка") }
        let stamped = try RelaySnapshotPolicy.stamp(for: snapshot, envelopeNode: node)
        guard stamped.sequence == sequence else { throw CoreError.badData("snapshot_seq Wi-Fi снимка") }
        return stamped
    }
}

public enum WifiSendResult: Equatable {
    case journal(entryID: String)
    case command(commandID: String, duplicate: Bool)
}

/// Чистые правила Wi-Fi адаптера поверх неизменяемого RelayPacket.
/// Ни body, ни eid, ни q, ни idempotency key не создаются заново при смене канала или перезапуске.
public enum WifiPacketPolicy {
    public static func journalBody(for packet: RelayPacket) throws -> Data {
        guard packet.kind == .journal, packet.entry.commandID == nil, packet.entry.q > 0,
              UUID(uuidString: packet.id) != nil, UUID(uuidString: packet.entry.eid) != nil,
              packet.idempotencyKey == packet.id, !packet.entry.data.isEmpty,
              packet.entry.data.utf8.count <= 1024 * 1024 else {
            throw CoreError.badData("Wi-Fi journal packet")
        }
        // В trusted body нет node_id/base_seq: автор определяется pair_token, relay cursor здесь не участвует.
        return try JSONSerialization.data(withJSONObject: [
            "entries": [["entry_id": packet.entry.eid, "data": packet.entry.data]],
        ], options: [.sortedKeys])
    }

    public static func commandBody(for packet: RelayPacket) throws -> Data {
        guard packet.kind == .command, let commandID = packet.entry.commandID,
              packet.entry.q == 0, UUID(uuidString: packet.entry.eid) != nil,
              RelayOutbox.validCommandID(commandID),
              packet.idempotencyKey == commandID, !packet.entry.data.isEmpty,
              packet.entry.data.utf8.count <= 256 * 1024 else {
            throw CoreError.badData("Wi-Fi command packet")
        }
        return try JSONSerialization.data(withJSONObject: [
            "command_id": commandID,
            "entry": packet.entry.data,
        ], options: [.sortedKeys])
    }

    public static func journalResult(data: Data, packet: RelayPacket) throws -> WifiSendResult {
        guard packet.kind == .journal else { throw CoreError.badData("Wi-Fi journal response") }
        let response = try decode(JournalResponse.self, from: data)
        let allIDs = response.accepted + response.duplicates
        // Одна отправленная запись должна быть ровно один раз либо accepted, либо duplicates.
        // Повторы внутри массива, пересечение массивов и неизвестные eid делают ACK недействительным.
        guard allIDs.count == 1, allIDs[0] == packet.entry.eid,
              UUID(uuidString: allIDs[0]) != nil else {
            throw CoreError.badData("Wi-Fi journal acknowledgement")
        }
        return .journal(entryID: packet.entry.eid)
    }

    public static func commandResult(data: Data, packet: RelayPacket) throws -> WifiSendResult {
        guard packet.kind == .command, let expected = packet.entry.commandID else {
            throw CoreError.badData("Wi-Fi command response")
        }
        let response = try decode(CommandResponse.self, from: data)
        guard response.command_id == expected, response.command_id == packet.idempotencyKey else {
            throw CoreError.badData("Wi-Fi command acknowledgement")
        }
        return .command(commandID: expected, duplicate: response.duplicate)
    }

    private static func decode<T: Decodable>(_ type: T.Type, from data: Data) throws -> T {
        guard data.count <= 2 * 1024 * 1024 else { throw CoreError.badData("размер Wi-Fi ответа") }
        do {
            return try JSONDecoder().decode(type, from: data)
        } catch {
            throw CoreError.badData("формат Wi-Fi ответа")
        }
    }

    private struct JournalResponse: Decodable {
        var accepted: [String]
        var duplicates: [String]
    }

    private struct CommandResponse: Decodable {
        var command_id: String
        var duplicate: Bool
    }
}
