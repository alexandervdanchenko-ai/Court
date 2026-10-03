import CourtCore
import Foundation
import UserNotifications

/// Местные напоминания о заседаниях и сроках (без сервера уведомлений). iOS хранит не больше 64 запланированных
/// уведомлений, поэтому планируются ближайшие.
enum Reminders {
    static func requestAccess(then: @escaping () -> Void = {}) {
        UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge]) { ok, _ in
            if ok { DispatchQueue.main.async { then() } }
        }
    }

    static func schedule(_ snap: Snapshot?) {
        guard let snap = snap else { return }
        let center = UNUserNotificationCenter.current()
        center.getNotificationSettings { settings in
            guard settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional else { return }
            var items: [(Date, String, String, String)] = []
            let now = Date()
            var msk = Calendar(identifier: .gregorian)
            msk.timeZone = TimeZone(identifier: "Europe/Moscow")!
            for c in snap.cases where !c.isArchive {
                if let d = c.hearingDate, d > now {
                    let title = "Заседание: № \(c.shortNumber)"
                    let body = [c.client, c.court].compactMap { $0 }.joined(separator: " · ")
                    if let eve = msk.date(bySettingHour: 19, minute: 0, second: 0, of: d.addingTimeInterval(-86400)), eve > now {
                        items.append((eve, title, "Завтра в \(time(d)). " + body, "h-\(c.id)-eve"))
                    }
                    let before = d.addingTimeInterval(-2 * 3600)
                    if before > now { items.append((before, title, "Через 2 часа, в \(time(d)). " + body, "h-\(c.id)-2h")) }
                }
                for dl in c.deadlines ?? [] where dl.done != true {
                    guard let due = dl.dueDate else { continue }
                    for (shift, label) in [(-3.0, "через 3 дня"), (0.0, "сегодня последний день")] {
                        if let at = msk.date(bySettingHour: 9, minute: 0, second: 0, of: due.addingTimeInterval(shift * 86400)), at > now {
                            items.append((at, "Срок: \(dl.title ?? "")", "№ \(c.shortNumber) — \(label)", "d-\(dl.id)-\(Int(shift))"))
                        }
                    }
                }
            }
            items.sort { $0.0 < $1.0 }
            center.removeAllPendingNotificationRequests()
            for (at, title, body, id) in items.prefix(60) {
                let content = UNMutableNotificationContent()
                content.title = title
                content.body = body
                content.sound = .default
                let comps = Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: at)
                center.add(UNNotificationRequest(identifier: id, content: content,
                                                 trigger: UNCalendarNotificationTrigger(dateMatching: comps, repeats: false)))
            }
        }
    }

    static func time(_ d: Date) -> String {
        let f = DateFormatter()
        f.dateFormat = "HH:mm"
        f.timeZone = TimeZone(identifier: "Europe/Moscow")
        return f.string(from: d)
    }
}
