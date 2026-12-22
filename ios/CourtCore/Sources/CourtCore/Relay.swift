import Foundation

/// Подтверждённая внутренними полями v2 позиция автора снимка. Поля конверта server_seq/received_at не используются.
public struct RelaySnapshotStamp: Codable, Equatable, Sendable {
    public var nodeID: String
    public var sequence: Int64
    public var generatedUTC: Int64

    public init(nodeID: String, sequence: Int64, generatedUTC: Int64) {
        self.nodeID = nodeID
        self.sequence = sequence
        self.generatedUTC = generatedUTC
    }

    /// generated_utc приходит в миллисекундах UNIX, как и timestamp снимка ПК.
    public var generatedDate: Date { Date(timeIntervalSince1970: TimeInterval(generatedUTC) / 1000.0) }
}

public enum RelaySnapshotPolicy {
    public static func stamp(for snapshot: Snapshot, envelopeNode: String) throws -> RelaySnapshotStamp {
        guard snapshot.v == 2, !envelopeNode.isEmpty, snapshot.node == envelopeNode,
              let sequence = snapshot.snapshot_seq, sequence > 0,
              let generated = snapshot.generated_utc, generated > 0 else {
            throw CoreError.badData("недействительный relay-снимок")
        }
        return RelaySnapshotStamp(nodeID: envelopeNode, sequence: sequence, generatedUTC: generated)
    }

    /// High-water mark хранится отдельно для каждого автора; равный или меньший seq никогда не заменяет состояние.
    public static func admits(_ candidate: RelaySnapshotStamp, highWater: Int64?) -> Bool {
        candidate.sequence > (highWater ?? 0)
    }

    /// Сначала не даём откатиться конкретному автору, затем сравниваем свежесть разных авторов по generated_utc.
    public static func preferred(_ candidate: RelaySnapshotStamp, over current: RelaySnapshotStamp) -> Bool {
        if candidate.nodeID == current.nodeID {
            if candidate.sequence != current.sequence { return candidate.sequence > current.sequence }
            return candidate.generatedUTC > current.generatedUTC
        }
        return candidate.generatedUTC > current.generatedUTC
    }
}

/// Проверенная приложением подписанная роль. CourtCore только переносит поля в heartbeat.
public struct RelayHeartbeatRole: Equatable, Sendable {
    public var nonce: String
    public var primary: String
    public var backup: [String]
    public var host: String?

    public init(nonce: String, primary: String, backup: [String], host: String? = nil) {
        self.nonce = nonce
        self.primary = primary
        self.backup = backup
        self.host = host
    }
}

/// Формат heartbeat, который расшифровывает и проверяет ПК в relay_sync.nodes.
public enum RelayHeartbeat {
    public static func sealed(node: String, name: String = "iPhone", version: String,
                              now: Date = Date(), key: SyncKey, installID: String? = nil,
                              device: String? = nil, role: RelayHeartbeatRole? = nil) throws -> String {
        let seconds = Int64(now.timeIntervalSince1970)
        var payload: [String: Any] = [
            "node": node,
            "name": name,
            "ts": seconds,
            "bot": false,
            "bot_since": NSNull(),
            "started": seconds,
            "version": version,
        ]
        if let installID = installID { payload["install_id"] = installID }
        if let device = device { payload["device"] = device }
        if let role = role {
            payload["role_nonce"] = role.nonce
            payload["role_primary"] = role.primary
            payload["role_backup"] = role.backup
            // Только телефон, назначенный primary, объявляет себя текущим хостом.
            if let host = role.host { payload["role_host"] = host }
        }
        let plaintext = try JSONSerialization.data(withJSONObject: payload, options: [.sortedKeys])
        return try key.seal(plaintext).base64EncodedString()
    }
}

/// Подтверждения pending принимаются только из валидного v2-снимка, а не из ACK или v1 peers.
public enum RelayPendingPolicy {
    private static func validStamp(for snapshot: Snapshot, stamp: RelaySnapshotStamp?) -> Bool {
        guard let stamp = stamp, let node = snapshot.node else { return false }
        return (try? RelaySnapshotPolicy.stamp(for: snapshot, envelopeNode: node)) == stamp
    }

    public static func shouldPruneEdit(snapshot: Snapshot, stamp: RelaySnapshotStamp?, node: String, q: Int64) -> Bool {
        guard q > 0, validStamp(for: snapshot, stamp: stamp) else { return false }
        return snapshot.relay_peers?[node].map { q <= $0 } ?? false
    }

    public static func shouldPruneCommand(snapshot: Snapshot, stamp: RelaySnapshotStamp?, commandID: String) -> Bool {
        guard validStamp(for: snapshot, stamp: stamp) else { return false }
        return snapshot.commands?.contains(where: { $0.g == commandID }) == true
    }
}

public struct RelayQueuedEntry: Codable, Equatable, Sendable {
    public var q: Int64
    public var eid: String
    public var ts: Int64
    public var n: String
    public var data: String
    public var commandID: String?

    public init(q: Int64, eid: String, ts: Int64, n: String, data: String, commandID: String? = nil) {
        self.q = q
        self.eid = eid
        self.ts = ts
        self.n = n
        self.data = data
        self.commandID = commandID
    }
}

public enum RelayPacketKind: String, Codable, Sendable {
    case journal
    case command
}

/// Неизменяемый пакет из одной записи. body сохраняется, поэтому retry не зависит от версии JSONEncoder.
public struct RelayPacket: Codable, Equatable, Sendable {
    public var id: String
    public var kind: RelayPacketKind
    public var entry: RelayQueuedEntry
    public var baseSeq: Int64
    public var body: Data

    public init(id: String, kind: RelayPacketKind, entry: RelayQueuedEntry, baseSeq: Int64, body: Data) {
        self.id = id
        self.kind = kind
        self.entry = entry
        self.baseSeq = baseSeq
        self.body = body
    }

    public var idempotencyKey: String {
        kind == .command ? entry.commandID ?? "" : id
    }
}

/// Файловый outbox автора. Все изменения сначала атомарно записываются на диск и лишь затем попадают в сеть.
/// Сетевой ACK удаляет запись только из транспортной очереди; PendingEdit живёт до подтверждения снимком ПК.
public final class RelayOutbox {
    private struct State: Codable {
        var nextQ: Int64 = 1
        var baseSeq: Int64 = 0
        var entries: [RelayQueuedEntry] = []
        var packet: RelayPacket?
    }

    private let file: URL
    private var state = State()
    private var damaged = false

    public init(file: URL) {
        self.file = file
        guard FileManager.default.fileExists(atPath: file.path) else { return }
        do {
            let decoded = try JSONDecoder().decode(State.self, from: Data(contentsOf: file))
            try Self.validate(decoded)
            state = decoded
        } catch {
            // Не перезаписываем повреждённую очередь пустым состоянием: нужна ручная диагностика/восстановление.
            damaged = true
        }
    }

    public var count: Int { state.entries.count }
    public var entries: [RelayQueuedEntry] { state.entries }
    public var nextQ: Int64 { state.nextQ }
    public var baseSeq: Int64 { state.baseSeq }
    public var activePacket: RelayPacket? { state.packet }

    @discardableResult
    public func enqueueEdit(table: String, gid: String, values: [String: Any], delete: Bool,
                            node: String, key: SyncKey) throws -> RelayQueuedEntry {
        let q = try allocateQ(in: state)
        let eid = UUID().uuidString.lowercased()
        let ts = JournalWriter.timestamp()
        var entry: [String: Any] = ["t": table, "g": gid, "ts": ts, "n": node, "q": q, "eid": eid]
        if delete { entry["d"] = 1 } else { entry["v"] = values }
        return try enqueue(entry: entry, q: q, eid: eid, ts: ts, node: node, commandID: nil, key: key)
    }

    @discardableResult
    public func enqueueCommand(commandID: String, kind: String, args: String,
                               node: String, key: SyncKey) throws -> RelayQueuedEntry {
        guard Self.validCommandID(commandID), !kind.isEmpty else { throw CoreError.badData("команда relay") }
        // Commands имеют отдельный server seq и не расходуют непрерывный q обычного journal.
        let q: Int64 = 0
        let eid = UUID().uuidString.lowercased()
        let ts = JournalWriter.timestamp()
        let values: [String: Any] = ["kind": kind, "args": args, "status": "new", "origin": "iPhone",
                                     "created_at": DateParse.ru(Date())]
        let entry: [String: Any] = ["t": "remote_commands", "g": commandID, "ts": ts, "n": node,
                                    "q": q, "eid": eid, "status": "new", "v": values]
        return try enqueue(entry: entry, q: q, eid: eid, ts: ts, node: node, commandID: commandID, key: key)
    }

    private func allocateQ(in state: State) throws -> Int64 {
        guard !damaged, state.nextQ > 0, state.nextQ < Int64.max else {
            throw CoreError.badData("счётчик очереди relay")
        }
        return state.nextQ
    }

    private func enqueue(entry: [String: Any], q: Int64, eid: String, ts: Int64, node: String,
                         commandID: String?, key: SyncKey) throws -> RelayQueuedEntry {
        let sealed = try key.journalLine(entry)
        let queued = RelayQueuedEntry(q: q, eid: eid, ts: ts, n: node, data: sealed, commandID: commandID)
        var updated = state
        if commandID == nil { updated.nextQ = q + 1 }
        updated.entries.append(queued)
        try persist(updated)
        state = updated
        return queued
    }

    /// Повторный вызов возвращает ранее сохранённый packet/body без учёта более новых записей.
    public func packet() throws -> RelayPacket? {
        guard !damaged else { throw CoreError.badData("локальная очередь relay повреждена") }
        if let packet = state.packet { return packet }
        guard let first = state.entries.first else { return nil }
        let kind: RelayPacketKind = first.commandID == nil ? .journal : .command
        let body: Data
        switch kind {
        case .journal:
            body = try JSONSerialization.data(withJSONObject: [
                "node_id": first.n,
                "base_seq": state.baseSeq,
                "entries": [["entry_id": first.eid, "data": first.data]],
            ], options: [.sortedKeys])
        case .command:
            guard let commandID = first.commandID, Self.validCommandID(commandID) else {
                throw CoreError.badData("команда relay")
            }
            body = try JSONSerialization.data(withJSONObject: [
                "node_id": first.n,
                "command_id": commandID,
                "entry": first.data,
            ], options: [.sortedKeys])
        }
        let packet = RelayPacket(id: UUID().uuidString.lowercased(), kind: kind, entry: first, baseSeq: state.baseSeq, body: body)
        var updated = state
        updated.packet = packet
        try persist(updated)
        state = updated
        return packet
    }

    /// При journal_base_mismatch этот метод не вызывается: packet и baseSeq остаются неизменными.
    /// Глобальный seq команды допустим как подтверждение доставки, но никогда не становится journal baseSeq.
    public func acknowledge(packetID: String, nextCursor: Int64) throws {
        guard !damaged, let packet = state.packet, packet.id == packetID else {
            throw CoreError.badData("подтверждение relay")
        }
        var updated = state
        switch packet.kind {
        case .journal:
            guard nextCursor >= packet.baseSeq else { throw CoreError.badData("подтверждение relay") }
            updated.baseSeq = nextCursor
        case .command:
            updated.baseSeq = state.baseSeq
        }
        updated.entries.removeAll { $0.eid == packet.entry.eid }
        updated.packet = nil
        try persist(updated)
        state = updated
    }

    /// Отключение удаляет sealed-записи, но сохраняет технические счётчики автора. Повторное подключение
    /// того же node не начинает q/base_seq заново и не провоцирует replay у уже синхронизированных ПК.
    public func reset() throws {
        guard !damaged else { throw CoreError.badData("локальная очередь relay повреждена") }
        var updated = State()
        updated.nextQ = state.nextQ
        updated.baseSeq = state.baseSeq
        try persist(updated)
        state = updated
    }

    private func persist(_ newState: State) throws {
        guard !damaged else { throw CoreError.badData("локальная очередь relay повреждена") }
        try Self.validate(newState)
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        let data = try JSONEncoder().encode(newState)
        try data.write(to: file, options: [.atomic])
    }

    private static func validate(_ state: State) throws {
        let journals = state.entries.filter { $0.commandID == nil }
        let commands = state.entries.filter { $0.commandID != nil }
        guard state.nextQ > 0, state.baseSeq >= 0,
              state.entries.allSatisfy({ UUID(uuidString: $0.eid) != nil }),
              journals.allSatisfy({ $0.q > 0 && $0.q < state.nextQ }),
              commands.allSatisfy({ $0.q == 0 && validCommandID($0.commandID ?? "") }),
              Set(journals.map(\.q)).count == journals.count,
              journals.map(\.q) == journals.map(\.q).sorted(),
              Set(commands.compactMap(\.commandID)).count == commands.count,
              Set(state.entries.map(\.eid)).count == state.entries.count else {
            throw CoreError.badData("локальная очередь relay повреждена")
        }
        if let packet = state.packet {
            guard UUID(uuidString: packet.id) != nil, packet.baseSeq == state.baseSeq,
                  state.entries.contains(where: { $0.eid == packet.entry.eid && $0 == packet.entry }),
                  !packet.idempotencyKey.isEmpty else {
                throw CoreError.badData("локальный пакет relay повреждён")
            }
        }
    }

    public static func validCommandID(_ id: String) -> Bool {
        let bytes = Array(id.utf8)
        guard !bytes.isEmpty, bytes.count <= 80 else { return false }
        return bytes.allSatisfy {
            (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 95 || $0 == 45
        }
    }
}
