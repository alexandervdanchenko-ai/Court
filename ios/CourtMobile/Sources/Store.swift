import CourtCore
import Foundation
import SwiftUI

/// Правка с телефона, ещё не применённая программой на компьютере (показывается поверх снимка).
struct PendingEdit: Codable, Identifiable {
    var id = UUID()
    var table: String
    var gid: String
    var caseGid: String?
    var values: Data           // JSON словаря значений
    var deleted = false
    var offset = 0             // legacy: размер журнала телефона после записи
    var created = Date()
    var q: Int64?              // relay: позиция автора, не peers/server_seq
    var eid: String?

    var dict: [String: Any] { (try? JSONSerialization.jsonObject(with: values)) as? [String: Any] ?? [:] }

    enum CodingKeys: String, CodingKey {
        case id, table, gid, caseGid, values, deleted, offset, created, q, eid
    }

    init(id: UUID = UUID(), table: String, gid: String, caseGid: String? = nil, values: Data,
         deleted: Bool = false, offset: Int = 0, created: Date = Date(), q: Int64? = nil, eid: String? = nil) {
        self.id = id
        self.table = table
        self.gid = gid
        self.caseGid = caseGid
        self.values = values
        self.deleted = deleted
        self.offset = offset
        self.created = created
        self.q = q
        self.eid = eid
    }

    /// Старый persisted JSON не содержит q/eid; остальные ранее добавленные поля тоже имеют безопасные default.
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            id: try c.decodeIfPresent(UUID.self, forKey: .id) ?? UUID(),
            table: try c.decode(String.self, forKey: .table),
            gid: try c.decode(String.self, forKey: .gid),
            caseGid: try c.decodeIfPresent(String.self, forKey: .caseGid),
            values: try c.decode(Data.self, forKey: .values),
            deleted: try c.decodeIfPresent(Bool.self, forKey: .deleted) ?? false,
            offset: try c.decodeIfPresent(Int.self, forKey: .offset) ?? 0,
            created: try c.decodeIfPresent(Date.self, forKey: .created) ?? Date(),
            q: try c.decodeIfPresent(Int64.self, forKey: .q),
            eid: try c.decodeIfPresent(String.self, forKey: .eid))
    }
}

@MainActor
final class Store: ObservableObject {
    static let syncDirName = "CourtMonitor-sync"

    @Published var snapshot: Snapshot?
    @Published var error: String?
    @Published var loading = false
    @Published var lastLoaded: Date?
    @Published private(set) var pending: [PendingEdit] = []
    @Published private(set) var folderURL: URL?
    @Published private(set) var key: SyncKey?
    @Published private(set) var gist: String?
    @Published private(set) var relay: URL?
    @Published private(set) var licenseInfo: LicenseInfo?
    @Published private(set) var relayQueueCount = 0
    @Published private(set) var pairing = false
    private(set) var gistToken: String?
    private var base: Snapshot?
    private var activationKey: String?
    private var phoneLicense: LicenseInfo?
    private var highWater: [String: Int64] = [:]
    private let outbox: RelayOutbox
    private var reloading = false
    private var flushing = false
    private var relayJournalBlocked = false
    static let shared = Store()

    let node: String
    let installID: String
    private let defaults = UserDefaults.standard

    var configured: Bool { key != nil && (folderURL != nil || gist != nil || relay != nil) }
    var transport: String { relay != nil ? "relay (HTTPS)" : folderURL != nil ? "OneDrive" : gist != nil ? "интернет (gist)" : "—" }
    var licenseLocked: Bool {
        guard let info = licenseInfo else { return false }
        return License.isLocked(info: info, now: Date())
    }
    var hardLocked: Bool { licenseLocked && licenseInfo?.lockMode == "hard" }
    var softLocked: Bool { licenseLocked && licenseInfo?.lockMode == "soft" }

    init() {
        if let n = defaults.string(forKey: "node") {
            node = n
        } else {
            node = "ios" + String(newGid().prefix(10))
            defaults.set(node, forKey: "node")
        }
        if let saved = defaults.string(forKey: "install_id"), UUID(uuidString: saved) != nil {
            installID = saved
        } else {
            installID = UUID().uuidString
            defaults.set(installID, forKey: "install_id")
        }
        let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        outbox = RelayOutbox(file: support.appendingPathComponent("relay", isDirectory: true)
            .appendingPathComponent("\(node)-outbox.json"))
        relayQueueCount = outbox.count
        if let data = defaults.data(forKey: "relay.high_water"),
           let saved = try? JSONDecoder().decode([String: Int64].self, from: data) { highWater = saved }
        if let data = defaults.data(forKey: "pending"), let p = try? JSONDecoder().decode([PendingEdit].self, from: data) {
            pending = p
        }
        if let code = Keychain.load("pair"), let p = try? PairInfo(code) {
            if let r = p.relay {
                // v2 без ранее подтверждённого activation key не становится активным и не откатывается на gist.
                if let activation = Keychain.load("relay.activation"), !activation.isEmpty {
                    key = p.key; gist = p.gist; gistToken = p.token
                    relay = r; activationKey = activation
                }
            } else {
                key = p.key; gist = p.gist; gistToken = p.token
            }
        }
        if relay != nil, let blob = defaults.string(forKey: "relay.license"),
           let saved = License.verify(blob: blob), saved.installID == installID {
            // Хранится подписанный envelope, а не редактируемые поля: подпись проверяется заново при каждом запуске.
            phoneLicense = saved; licenseInfo = saved
        }
        if let bm = defaults.data(forKey: "folder") {
            var stale = false
            if let url = try? URL(resolvingBookmarkData: bm, options: [], relativeTo: nil, bookmarkDataIsStale: &stale) {
                _ = url.startAccessingSecurityScopedResource()
                folderURL = url
                if stale, let nb = try? url.bookmarkData() { defaults.set(nb, forKey: "folder") }
            }
        }
    }

    // MARK: настройка
    func setFolder(_ picked: URL) {
        _ = picked.startAccessingSecurityScopedResource()
        var url = picked
        let child = picked.appendingPathComponent(Store.syncDirName, isDirectory: true)
        if picked.lastPathComponent != Store.syncDirName, FileManager.default.fileExists(atPath: child.path) { url = child }
        if let bm = try? picked.bookmarkData() { defaults.set(bm, forKey: "folder") }
        defaults.set(url.path == picked.path ? "" : Store.syncDirName, forKey: "folderSuffix")
        folderURL = url
        Task { await reload() }
    }

    /// Для v2 новая конфигурация публикуется только после activate, проверки install_id и sealed heartbeat.
    func setPairCode(_ code: String) async throws {
        let p = try PairInfo(code)
        pairing = true
        defer { pairing = false }
        if let relayURL = p.relay {
            guard let activation = p.activationKey else { throw CoreError.badKey }
            let client = RelayClient(baseURL: relayURL, key: p.key, installID: installID, activationKey: activation, node: node)
            let activatedLicense = try await client.activate()
            guard Keychain.save("relay.activation", activation), Keychain.save("pair", code) else {
                throw CoreError.badData("не удалось сохранить подключение в связке ключей")
            }
            key = p.key; gist = p.gist; gistToken = p.token
            relay = relayURL; activationKey = activation
            phoneLicense = activatedLicense; licenseInfo = activatedLicense
            if let blob = activatedLicense.signedBlob { defaults.set(blob, forKey: "relay.license") }
            relayJournalBlocked = false
            error = nil
        } else {
            guard Keychain.save("pair", code) else {
                throw CoreError.badData("не удалось сохранить подключение в связке ключей")
            }
            Keychain.delete("relay.activation")
            defaults.removeObject(forKey: "relay.license")
            key = p.key; gist = p.gist; gistToken = p.token
            relay = nil; activationKey = nil; phoneLicense = nil; licenseInfo = nil
            relayJournalBlocked = false
            error = nil
        }
        await reload()
    }

    func reset() {
        defaults.removeObject(forKey: "folder")
        defaults.removeObject(forKey: "folderSuffix")
        defaults.removeObject(forKey: "relay.high_water")
        defaults.removeObject(forKey: "relay.license")
        Keychain.delete("pair")
        Keychain.delete("relay.activation")
        folderURL = nil; key = nil; gist = nil; gistToken = nil; relay = nil; activationKey = nil
        snapshot = nil; base = nil; licenseInfo = nil; phoneLicense = nil; highWater = [:]
        relayJournalBlocked = false
        do {
            try outbox.reset()
            pending = []
            persistPending()
            relayQueueCount = 0
            error = nil
        } catch {
            // Явный reset не должен молча потерять локальные правки, если файл очереди не удалился.
            relayQueueCount = outbox.count
            self.error = "Не удалось удалить локальную очередь relay; правки сохранены."
        }
    }

    // MARK: загрузка снимков
    func reload() async {
        guard let key = key, configured, !reloading else { return }
        reloading = true
        loading = true
        defer { reloading = false; loading = false }
        let folder = folderURL, gist = gist, token = gistToken
        let relayClient = makeRelayClient()
        var legacySnapshots: [MobileSnapshot] = []
        var relaySnapshots: [MobileSnapshot] = []
        var errors: [String] = []

        if let relayClient = relayClient {
            do {
                let info = try await relayClient.refreshLicense()
                phoneLicense = info
                licenseInfo = info
                if let blob = info.signedBlob { defaults.set(blob, forKey: "relay.license") }
            } catch {
                errors.append("Лицензия relay: \(error.localizedDescription)")
            }
        }
        if let folder = folder {
            do {
                legacySnapshots.append(contentsOf: try await Task.detached(priority: .userInitiated) { try Store.readSnapshots(folder: folder, key: key) }.value)
            } catch { errors.append("OneDrive: \(error.localizedDescription)") }
        }
        if let gist = gist {
            do {
                legacySnapshots.append(try await GistChannel.readSnapshot(gist: gist, token: token, key: key))
            } catch { errors.append("Интернет: \(error.localizedDescription)") }
        }
        if let relayClient = relayClient {
            do { relaySnapshots = try await relayClient.readSnapshots() }
            catch { errors.append("Relay: \(error.localizedDescription)") }
        }

        // V2 из relay и dual-write OneDrive/gist проходит одну внутреннюю проверку автора и seq.
        var normalized: [MobileSnapshot] = []
        for original in legacySnapshots + relaySnapshots {
            var candidate = original
            if candidate.snapshot.v == 2 {
                guard let author = candidate.snapshot.node else {
                    errors.append("V2-снимок без автора отклонён.")
                    continue
                }
                do {
                    candidate.relayStamp = try RelaySnapshotPolicy.stamp(for: candidate.snapshot, envelopeNode: author)
                    normalized.append(candidate)
                } catch {
                    errors.append("Недействительный V2-снимок отклонён.")
                }
            } else {
                candidate.relayStamp = nil
                normalized.append(candidate)
            }
        }

        // Используем прежний highWater до конца выбора, чтобы не отбросить лучший снимок этой загрузки.
        var byAuthor: [String: MobileSnapshot] = [:]
        for candidate in normalized {
            guard let stamp = candidate.relayStamp,
                  RelaySnapshotPolicy.admits(stamp, highWater: highWater[stamp.nodeID]) else { continue }
            if let current = byAuthor[stamp.nodeID], let currentStamp = current.relayStamp {
                if RelaySnapshotPolicy.preferred(stamp, over: currentStamp) { byAuthor[stamp.nodeID] = candidate }
            } else {
                byAuthor[stamp.nodeID] = candidate
            }
        }
        let legacyCandidates = normalized.filter { candidate in
            guard candidate.relayStamp == nil else { return false }
            guard let author = candidate.snapshot.node else { return true }
            // После появления валидного v2 автор больше не может откатиться на v1; чистый legacy без highWater не меняется.
            return highWater[author] == nil && byAuthor[author] == nil
        }
        let candidates = legacyCandidates + Array(byAuthor.values)
        let selected: MobileSnapshot? = candidates.reduce(nil) { best, candidate in
            guard let best = best else { return candidate }
            return isFresher(candidate, than: best) ? candidate : best
        }
        if let selected = selected {
            base = selected.snapshot
            if relay != nil {
                // Снимок ПК не может заблокировать телефон; подходит только подписанная лицензия этого install_id.
                licenseInfo = phoneLicense ?? (selected.license?.installID == installID ? selected.license : nil)
            } else {
                licenseInfo = selected.license
            }
            prunePending(selected.snapshot, stamp: selected.relayStamp)
            snapshot = overlay(selected.snapshot)
            lastLoaded = Date()
            Reminders.schedule(snapshot)
        }
        // High-water отражает снимок, реально применённый к состоянию экрана. Невыбранный объект ещё не
        // считается принятым: иначе при исчезновении другого канала его нельзя было бы выбрать повторно.
        if let stamp = selected?.relayStamp, stamp.sequence > (highWater[stamp.nodeID] ?? 0) {
            highWater[stamp.nodeID] = stamp.sequence
            persistHighWater()
        }
        error = errors.isEmpty ? nil : errors.joined(separator: "\n")

        // Запуск, pull-to-refresh и background refresh используют один и тот же reload + flush.
        if relayClient != nil { _ = await flushRelay() }
    }

    private func isFresher(_ candidate: MobileSnapshot, than current: MobileSnapshot) -> Bool {
        if let a = candidate.relayStamp, let b = current.relayStamp { return RelaySnapshotPolicy.preferred(a, over: b) }
        if let a = candidate.relayStamp {
            guard let legacyDate = DateParse.any(current.snapshot.generated) else { return true }
            return a.generatedDate > legacyDate
        }
        if let b = current.relayStamp {
            guard let legacyDate = DateParse.any(candidate.snapshot.generated) else { return false }
            return legacyDate > b.generatedDate
        }
        if let a = DateParse.any(candidate.snapshot.generated), let b = DateParse.any(current.snapshot.generated) { return a > b }
        return candidate.snapshot.generated > current.snapshot.generated
    }

    private func persistHighWater() {
        if let data = try? JSONEncoder().encode(highWater) { defaults.set(data, forKey: "relay.high_water") }
    }

    /// Сохраняем все v2 для общего per-author выбора; чистый v1 по-прежнему предварительно берёт max(generated).
    nonisolated static func readSnapshots(folder: URL, key: SyncKey) throws -> [MobileSnapshot] {
        let dir = folder.appendingPathComponent("mobile", isDirectory: true)
        var files: [URL] = []
        var coordError: NSError?
        NSFileCoordinator().coordinate(readingItemAt: dir, options: [], error: &coordError) { url in
            files = (try? FileManager.default.contentsOfDirectory(at: url, includingPropertiesForKeys: [.contentModificationDateKey]))?
                .filter { $0.lastPathComponent.hasPrefix("snapshot-") } ?? []
        }
        var v2: [MobileSnapshot] = []
        var bestLegacy: MobileSnapshot?
        var lastError: Error = CoreError.noSnapshot
        for f in files {
            var data: Data?
            NSFileCoordinator().coordinate(readingItemAt: f, options: [], error: &coordError) { url in
                data = try? Data(contentsOf: url)
            }
            guard let d = data else { continue }
            do {
                let s = try decodeMobileSnapshot(d, key: key)
                if s.snapshot.v == 2 {
                    v2.append(s)
                } else if bestLegacy == nil || s.snapshot.generated > bestLegacy!.snapshot.generated {
                    bestLegacy = s
                }
            } catch {
                lastError = error
            }
        }
        let result = v2 + (bestLegacy.map { [$0] } ?? [])
        if !result.isEmpty { return result }
        throw lastError
    }

    // MARK: правки и persistent outbox
    private func persistPending() {
        if let d = try? JSONEncoder().encode(pending) { defaults.set(d, forKey: "pending") }
    }

    private func prunePending(_ snap: Snapshot, stamp: RelaySnapshotStamp?) {
        let legacyApplied = snap.peers?[node] ?? 0
        pending.removeAll { edit in
            if edit.table == "remote_commands", edit.eid != nil {
                // Relay-команда подтверждается только появлением commandID в валидном v2-снимке ПК.
                return RelayPendingPolicy.shouldPruneCommand(snapshot: snap, stamp: stamp, commandID: edit.gid)
            }
            if let q = edit.q {
                // Для relay-правки v1 и сетевой ACK ничего не подтверждают: нужен v2 relay_peers[node].
                return RelayPendingPolicy.shouldPruneEdit(snapshot: snap, stamp: stamp, node: node, q: q)
            }
            return edit.offset > 0 && edit.offset <= legacyApplied
        }
        // Ни legacy, ни relay-правки больше не удаляются по возрасту.
        persistPending()
    }

    /// Записать правку в выбранный журнал и сразу показать её.
    func write(_ table: String, gid: String, values: [String: Any] = [:], delete: Bool = false, caseGid: String? = nil) {
        guard let key = key, configured else { error = CoreError.noFolder.localizedDescription; return }
        if relay != nil {
            do {
                let data = try JSONSerialization.data(withJSONObject: values)
                let queued = try outbox.enqueueEdit(table: table, gid: gid, values: values, delete: delete, node: node, key: key)
                pending.append(PendingEdit(table: table, gid: gid, caseGid: caseGid, values: data, deleted: delete,
                                           q: queued.q, eid: queued.eid))
                persistPending()
                relayQueueCount = outbox.count
                if let b = base { snapshot = overlay(b) }
                Task { _ = await self.flushRelay() }
            } catch {
                self.error = "Правка не сохранена в очередь relay: \(error.localizedDescription)"
            }
            return
        }

        let local = GistChannel.localJournalFolder()
        let w = JournalWriter(node: node, key: key, folder: folderURL ?? local)
        let entry = delete ? w.delete(table, gid: gid) : w.update(table, gid: gid, values: values)
        do {
            let size = try w.append([entry])
            let data = (try? JSONSerialization.data(withJSONObject: values)) ?? Data("{}".utf8)
            pending.append(PendingEdit(table: table, gid: gid, caseGid: caseGid, values: data, deleted: delete, offset: size))
            persistPending()
            if let b = base { snapshot = overlay(b) }
            if folderURL == nil, let gist = gist {
                let file = w.file, node = node, token = gistToken
                Task {
                    do { try await GistChannel.uploadJournal(gist: gist, token: token, node: node, file: file) }
                    catch { self.error = "Правка сохранена на телефоне, но не отправлена: \(error.localizedDescription)" }
                }
            }
        } catch {
            self.error = "Правка не записана: \(error.localizedDescription)"
        }
    }

    private func makeRelayClient() -> RelayClient? {
        guard let relay = relay, let activationKey = activationKey, let key = key else { return nil }
        return RelayClient(baseURL: relay, key: key, installID: installID, activationKey: activationKey, node: node)
    }

    @discardableResult
    private func flushRelay() async -> Bool {
        guard !flushing, !relayJournalBlocked, let client = makeRelayClient() else { return false }
        flushing = true
        defer { flushing = false; relayQueueCount = outbox.count }
        do {
            while let packet = try outbox.packet() {
                let result = try await client.send(packet)
                let cursor: Int64
                switch (packet.kind, result) {
                case (.journal, .journal(let entryID, let nextCursor)) where entryID == packet.entry.eid:
                    cursor = nextCursor
                case (.command, .command(let commandID, _)) where commandID == packet.entry.commandID:
                    // Command seq принадлежит серверному потоку команд, а не journal cursor.
                    cursor = packet.baseSeq
                default:
                    throw RelayError.invalidResponse
                }
                try outbox.acknowledge(packetID: packet.id, nextCursor: cursor)
                relayQueueCount = outbox.count
            }
            return true
        } catch let relayError as RelayError {
            if case .journalBaseMismatch = relayError { relayJournalBlocked = true }
            appendError(relayError.localizedDescription)
        } catch {
            appendError("Очередь relay сохранена: \(error.localizedDescription)")
        }
        return false
    }

    private func appendError(_ text: String) {
        let existing = error?.components(separatedBy: "\n") ?? []
        error = (existing + [text]).reduce(into: [String]()) { result, line in
            if !line.isEmpty && !result.contains(line) { result.append(line) }
        }.joined(separator: "\n")
    }

    /// Повторная отправка: relay использует сохранённый packet/idempotency key, legacy — прежний gist-журнал.
    func resendJournal() async {
        if relay != nil {
            if await flushRelay() { error = nil }
            return
        }
        guard folderURL == nil, let gist = gist, let key = key else { return }
        let file = JournalWriter(node: node, key: key, folder: GistChannel.localJournalFolder()).file
        guard FileManager.default.fileExists(atPath: file.path) else { return }
        try? await GistChannel.uploadJournal(gist: gist, token: gistToken, node: node, file: file)
    }

    func updateCase(_ c: Snapshot.Case, _ values: [String: Any]) {
        guard let g = c.g else { return }
        write("cases", gid: g, values: values, caseGid: g)
    }

    func addPlan(_ c: Snapshot.Case, kind: String, text: String, due: String) {
        guard let cg = c.g else { return }
        var v: [String: Any] = ["case_id": cg, "kind": kind, "text": text, "done": 0, "source": "телефон",
                                "created_at": DateParse.ru(Date())]
        if let h = c.next_hearing, !h.isEmpty { v["hearing"] = h }
        if let d = DateParse.any(due) { v["due"] = Store.isoDay(d) }
        write("hearing_plan", gid: newGid(), values: v, caseGid: cg)
    }

    func setPlanDone(_ c: Snapshot.Case, _ item: Snapshot.PlanItem, _ done: Bool) {
        guard let g = item.g else { return }
        let doneAt: Any = done ? DateParse.ru(Date()) : NSNull()
        write("hearing_plan", gid: g, values: ["done": done ? 1 : 0, "done_at": doneAt], caseGid: c.g)
    }

    func deletePlan(_ c: Snapshot.Case, _ item: Snapshot.PlanItem) {
        guard let g = item.g else { return }
        write("hearing_plan", gid: g, delete: true, caseGid: cg)
    }

    func setDeadlineDone(_ c: Snapshot.Case, _ d: Snapshot.Deadline, _ done: Bool) {
        guard let g = d.g else { return }
        write("deadlines", gid: g, values: ["done": done ? 1 : 0], caseGid: c.g)
    }

    func addWrit(_ c: Snapshot.Case, _ values: [String: Any]) {
        guard let cg = c.g else { return }
        var v = values
        v["case_id"] = cg
        v["site_key"] = "manual:" + String(newGid().prefix(16))
        v["source"] = "телефон"
        if v["kind"] == nil { v["kind"] = "main" }
        write("writs", gid: newGid(), values: v, caseGid: cg)
    }

    func command(_ kind: String, args: [String: Any]) {
        let a = (try? JSONSerialization.data(withJSONObject: args)).flatMap { String(data: $0, encoding: .utf8) } ?? "{}"
        if relay != nil {
            guard let key = key, configured else { return }
            let commandID = newGid()
            let values: [String: Any] = ["kind": kind, "args": a, "status": "new", "origin": "iPhone",
                                         "created_at": DateParse.ru(Date())]
            do {
                let data = try JSONSerialization.data(withJSONObject: values)
                let queued = try outbox.enqueueCommand(commandID: commandID, kind: kind, args: a, node: node, key: key)
                pending.append(PendingEdit(table: "remote_commands", gid: commandID, values: data,
                                           q: nil, eid: queued.eid))
                persistPending()
                relayQueueCount = outbox.count
                if let b = base { snapshot = overlay(b) }
                Task { _ = await self.flushRelay() }
            } catch {
                error = "Команда не сохранена в очередь relay: \(error.localizedDescription)"
            }
            return
        }
        // Только legacy pairing использует обычный v1-журнал для команды.
        write("remote_commands", gid: newGid(), values: ["kind": kind, "args": a, "status": "new", "origin": "iPhone",
                                                         "created_at": DateParse.ru(Date())])
    }

    // MARK: наложение неприменённых правок
    private func overlay(_ snap: Snapshot) -> Snapshot {
        var s = snap
        for p in pending {
            let v = p.dict
            switch p.table {
            case "cases":
                guard let i = s.cases.firstIndex(where: { $0.g == p.gid }) else { continue }
                if let x = v["notes"] as? String { s.cases[i].notes = x }
                if let x = v["client"] as? String { s.cases[i].client = x }
                if let x = v["status"] as? String { s.cases[i].status = x }
                if let x = v["state"] as? String { s.cases[i].state = x }
                if let x = v["opponent"] as? String { s.cases[i].opponent = x }
                if let x = v["monitored"] as? Int { s.cases[i].monitored = x }
            case "hearing_plan":
                guard let cg = p.caseGid, let i = s.cases.firstIndex(where: { $0.g == cg }) else { continue }
                var plan = s.cases[i].plan ?? []
                if p.deleted {
                    plan.removeAll { $0.g == p.gid }
                } else if let j = plan.firstIndex(where: { $0.g == p.gid }) {
                    if let d = v["done"] as? Int { plan[j].done = d == 1 }
                } else {
                    plan.append(Snapshot.PlanItem(g: p.gid, kind: v["kind"] as? String, text: v["text"] as? String,
                                                  due: v["due"] as? String, hearing: v["hearing"] as? String, done: false,
                                                  source: "телефон"))
                }
                s.cases[i].plan = plan
            case "deadlines":
                guard let cg = p.caseGid, let i = s.cases.firstIndex(where: { $0.g == cg }),
                      let j = s.cases[i].deadlines?.firstIndex(where: { $0.g == p.gid }) else { continue }
                if let d = v["done"] as? Int { s.cases[i].deadlines?[j].done = d == 1 }
            case "writs":
                guard let cg = p.caseGid, let i = s.cases.firstIndex(where: { $0.g == cg }) else { continue }
                if s.cases[i].writs?.contains(where: { $0.g == p.gid }) == true { continue }
                var w = s.cases[i].writs ?? []
                w.append(Snapshot.WritRecord(g: p.gid, kind: v["kind"] as? String, source: "телефон",
                                             requested: v["requested"] as? String, way: v["request_way"] as? String,
                                             ref: v["request_ref"] as? String, issued: v["issued"] as? String,
                                             number: v["number"] as? String, recipient: v["recipient"] as? String,
                                             sent: v["sent"] as? String, received: v["received"] as? String,
                                             note: v["note"] as? String))
                s.cases[i].writs = w
            case "remote_commands":
                if s.commands?.contains(where: { $0.g == p.gid }) == true { continue }
                var c = s.commands ?? []
                c.insert(Snapshot.Command(g: p.gid, kind: v["kind"] as? String, args: v["args"] as? String,
                                          status: "отправлена", result: "ждёт компьютера", created: v["created_at"] as? String,
                                          done: nil), at: 0)
                s.commands = c
            default:
                continue
            }
        }
        return s
    }

    var pendingCount: Int { pending.count }

    nonisolated static func isoDay(_ d: Date) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "en_US_POSIX")
        f.timeZone = TimeZone(identifier: "Europe/Moscow")
        f.dateFormat = "yyyy-MM-dd"
        return f.string(from: d)
    }

    func caseByGid(_ g: String?) -> Snapshot.Case? {
        guard let g = g else { return nil }
        return snapshot?.cases.first { $0.g == g }
    }
}
