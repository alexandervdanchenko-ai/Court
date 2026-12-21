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
    var offset = 0             // размер журнала телефона после записи
    var created = Date()

    var dict: [String: Any] { (try? JSONSerialization.jsonObject(with: values)) as? [String: Any] ?? [:] }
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
    @Published private(set) var licenseInfo: LicenseInfo?
    private(set) var gistToken: String?
    private var base: Snapshot?
    static let shared = Store()

    let node: String
    private let defaults = UserDefaults.standard

    var configured: Bool { key != nil && (folderURL != nil || gist != nil) }
    var transport: String { folderURL != nil ? "OneDrive" : gist != nil ? "интернет (gist)" : "—" }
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
        if let data = defaults.data(forKey: "pending"), let p = try? JSONDecoder().decode([PendingEdit].self, from: data) {
            pending = p
        }
        if let code = Keychain.load("pair"), let p = try? PairInfo(code) {
            key = p.key; gist = p.gist; gistToken = p.token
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

    func setPairCode(_ code: String) throws {
        let p = try PairInfo(code)
        Keychain.save("pair", code)
        key = p.key; gist = p.gist; gistToken = p.token
        Task { await reload() }
    }

    func reset() {
        defaults.removeObject(forKey: "folder")
        Keychain.delete("pair")
        folderURL = nil; key = nil; gist = nil; gistToken = nil; snapshot = nil; base = nil; licenseInfo = nil
    }

    // MARK: загрузка снимка
    func reload() async {
        guard let key = key, configured else { return }
        loading = true
        defer { loading = false }
        let folder = folderURL, gist = gist, token = gistToken
        var snaps: [MobileSnapshot] = []
        var errors: [String] = []
        if let folder = folder {
            do {
                snaps.append(try await Task.detached(priority: .userInitiated) { try Store.readLatest(folder: folder, key: key) }.value)
            } catch { errors.append("OneDrive: \(error.localizedDescription)") }
        }
        if let gist = gist {
            do {
                snaps.append(try await GistChannel.readSnapshot(gist: gist, token: token, key: key))
            } catch { errors.append("Интернет: \(error.localizedDescription)") }
        }
        guard let snap = snaps.max(by: { $0.snapshot.generated < $1.snapshot.generated }) else {
            error = errors.joined(separator: "\n")
            return
        }
        base = snap.snapshot
        licenseInfo = snap.license
        prunePending(snap.snapshot)
        snapshot = overlay(snap.snapshot)
        lastLoaded = Date()
        error = nil
        Reminders.schedule(snapshot)
    }

    nonisolated static func readLatest(folder: URL, key: SyncKey) throws -> MobileSnapshot {
        let dir = folder.appendingPathComponent("mobile", isDirectory: true)
        var files: [URL] = []
        var coordError: NSError?
        NSFileCoordinator().coordinate(readingItemAt: dir, options: [], error: &coordError) { url in
            files = (try? FileManager.default.contentsOfDirectory(at: url, includingPropertiesForKeys: [.contentModificationDateKey]))?
                .filter { $0.lastPathComponent.hasPrefix("snapshot-") } ?? []
        }
        var best: MobileSnapshot?
        var lastError: Error = CoreError.noSnapshot
        for f in files {
            var data: Data?
            NSFileCoordinator().coordinate(readingItemAt: f, options: [], error: &coordError) { url in
                data = try? Data(contentsOf: url)
            }
            guard let d = data else { continue }
            do {
                let s = try decodeMobileSnapshot(d, key: key)
                if best == nil || s.snapshot.generated > best!.snapshot.generated { best = s }
            } catch {
                lastError = error
            }
        }
        if let b = best { return b }
        throw lastError
    }

    // MARK: правки
    private func persistPending() {
        if let d = try? JSONEncoder().encode(pending) { defaults.set(d, forKey: "pending") }
    }

    private func prunePending(_ snap: Snapshot) {
        let applied = snap.peers?[node] ?? 0
        pending.removeAll { $0.offset > 0 && $0.offset <= applied }
        pending.removeAll { Date().timeIntervalSince($0.created) > 14 * 86400 }
        persistPending()
    }

    /// Записать правку в журнал телефона и сразу показать её.
    func write(_ table: String, gid: String, values: [String: Any] = [:], delete: Bool = false, caseGid: String? = nil) {
        guard let key = key, configured else { error = CoreError.noFolder.localizedDescription; return }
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

    /// Повторная отправка журнала телефона через интернет (если прошлая не удалась).
    func resendJournal() async {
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
        write("hearing_plan", gid: g, delete: true, caseGid: c.g)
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
