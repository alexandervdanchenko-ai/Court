import BackgroundTasks
import CourtCore
import Foundation
import UserNotifications

/// Мониторинг дел самим телефоном: карточки дел на сайтах судов (sudrf.ru, mos-gorsud.ru, кассационные суды)
/// читаются по ссылкам из программы; новые строки движения дела, заседания и документы — уведомлением на телефоне
/// и командой компьютеру «проверить дело», чтобы он загрузил сведения в программу. ГАС «Правосудие» и личный
/// кабинет mos-gorsud.ru телефон не открывает.
@MainActor
final class PhoneMonitor: ObservableObject {
    static let shared = PhoneMonitor()
    static let taskId = "ru.danchenko.courtmonitor.refresh"

    @Published private(set) var watches: [String: CaseWatch] = [:]
    @Published private(set) var running = false
    @Published private(set) var progress = (done: 0, total: 0)
    @Published private(set) var lastRun: Date?
    @Published var enabled: Bool {
        didSet { UserDefaults.standard.set(enabled, forKey: "monitor.enabled"); if enabled { Self.scheduleBackground() } }
    }

    private let file = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
        .appendingPathComponent("watches.json")

    init() {
        enabled = UserDefaults.standard.object(forKey: "monitor.enabled") as? Bool ?? true
        lastRun = UserDefaults.standard.object(forKey: "monitor.last") as? Date
        if let d = try? Data(contentsOf: file), let w = try? JSONDecoder().decode([String: CaseWatch].self, from: d) { watches = w }
    }

    private func save() {
        try? FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        if let d = try? JSONEncoder().encode(watches) { try? d.write(to: file) }
    }

    func watch(_ gid: String?) -> CaseWatch? { gid.flatMap { watches[$0] } }

    /// Проверить дела; deadline — для фоновой проверки (iOS даёт около 30 секунд). Возвращает число новых записей.
    @discardableResult
    func run(store: Store, only: [Snapshot.Case]? = nil, deadline: Date? = nil) async -> Int {
        guard !running, let snap = store.snapshot else { return 0 }
        running = true
        defer { running = false; save() }
        var cases = (only ?? snap.cases).filter { ($0.monitored ?? 1) == 1 && !$0.isArchive && ($0.url ?? "").hasPrefix("http") }
        cases.sort { (watches[$0.id]?.lastCheck ?? .distantPast) < (watches[$1.id]?.lastCheck ?? .distantPast) }
        progress = (0, cases.count)
        var found = 0
        for c in cases {
            if let d = deadline, Date() > d { break }
            found += await check(c, store: store)
            progress.done += 1
        }
        if only == nil {
            lastRun = Date()
            UserDefaults.standard.set(lastRun, forKey: "monitor.last")
        }
        return found
    }

    private func check(_ c: Snapshot.Case, store: Store) async -> Int {
        guard let s = c.url, let url = URL(string: s) else { return 0 }
        var w = watches[c.id] ?? CaseWatch()
        w.lastCheck = Date()
        defer { watches[c.id] = w }
        do {
            var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 25)
            req.setValue("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1",
                         forHTTPHeaderField: "User-Agent")
            req.setValue("ru-RU,ru;q=0.9", forHTTPHeaderField: "Accept-Language")
            let (data, resp) = try await URLSession.shared.data(for: req)
            let html = SitePage.decode(data, contentType: (resp as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Type"))
            let rows = SitePage.rows(html)
            if SitePage.isBlocked(html, rows: rows) {
                w.lastError = "сайт не показал карточку (проверка или временная недоступность) — проверит компьютер"
                return 0
            }
            w.lastError = nil
            let known = (c.events ?? []).map { (($0.date ?? "").lowercased(), ($0.name ?? "")) }
            let news = diffRows(rows, watch: &w, known: known)
            if let h = SitePage.nextHearing(rows) {
                let text = DateParse.ru(h.0)
                if w.siteHearing != nil && w.siteHearing != text && c.hearingDate.map({ DateParse.ru($0) }) != text {
                    notify(c, "Назначено заседание: \(text)")
                    w.news.insert("\(DateParse.ru(Date())): назначено заседание \(text)", at: 0)
                }
                w.siteHearing = text
            }
            if !news.isEmpty {
                for r in news.prefix(5) {
                    w.news.insert("\(DateParse.ru(Date())): \(r.text)", at: 0)
                }
                notify(c, news.prefix(3).map { $0.text }.joined(separator: "\n") + (news.count > 3 ? "\n… и ещё \(news.count - 3)" : ""))
                store.command("check", args: ["case": c.g ?? ""])      // компьютер загрузит сведения в программу
            }
            w.news = Array(w.news.prefix(30))
            return news.count
        } catch {
            w.lastError = "нет связи с сайтом суда: \(error.localizedDescription)"
            return 0
        }
    }

    private func notify(_ c: Snapshot.Case, _ body: String) {
        let content = UNMutableNotificationContent()
        content.title = "№ \(c.shortNumber) — изменения на сайте суда"
        content.body = body
        content.sound = .default
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "m-\(c.id)-\(Date().timeIntervalSince1970)",
                                                                     content: content, trigger: nil))
    }

    // MARK: фоновая проверка
    static func registerBackground() {
        BGTaskScheduler.shared.register(forTaskWithIdentifier: taskId, using: nil) { task in
            guard let t = task as? BGAppRefreshTask else { task.setTaskCompleted(success: false); return }
            scheduleBackground()
            let job = Task { @MainActor in
                await Store.shared.reload()
                await PhoneMonitor.shared.run(store: Store.shared, deadline: Date().addingTimeInterval(25))
                t.setTaskCompleted(success: true)
            }
            t.expirationHandler = { job.cancel(); t.setTaskCompleted(success: false) }
        }
    }

    static func scheduleBackground() {
        let r = BGAppRefreshTaskRequest(identifier: taskId)
        r.earliestBeginDate = Date().addingTimeInterval(60 * 60)
        try? BGTaskScheduler.shared.submit(r)
    }
}
