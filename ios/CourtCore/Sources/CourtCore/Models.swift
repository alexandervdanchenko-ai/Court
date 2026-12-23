import Foundation

public struct Snapshot: Codable {
    public var v: Int
    public var generated: String
    public var app_version: String?
    public var node: String?
    public var node_name: String?
    public var categories: [String]?
    public var states: [String]?
    public var groups: [Group]?
    public var cases: [Case]
    public var changes: [Change]?
    public var gas: [Appeal]?
    public var mos_lk: [LkItem]?
    public var commands: [Command]?
    public var peers: [String: Int]?
    public var relay_peers: [String: Int64]?
    /// Внутренние v2-поля автора снимка; server_seq из relay-конверта сюда не копируется.
    public var snapshot_seq: Int64?
    public var generated_utc: Int64?

    public struct Group: Codable, Hashable { public var g: String?; public var name: String }

    public struct Case: Codable, Identifiable, Hashable {
        public var id: String { g ?? "\(rid ?? 0)" }
        public var g: String?
        public var rid: Int?
        public var number: String?
        public var uid: String?
        public var url: String?
        public var client: String?
        public var status: String?
        public var state: String?
        public var instance: String?
        public var category: String?
        public var judge: String?
        public var parties: String?
        public var opponent: String?
        public var next_hearing: String?
        public var result: String?
        public var notes: String?
        public var monitored: Int?
        public var last_checked: String?
        public var check_status: String?
        public var check_error: String?
        public var entry_date: String?
        public var decision_date: String?
        public var fi_number: String?
        public var fi_court: String?
        public var court: String?
        public var groups: [String]?
        public var writ: Writ?
        public var brief: String?
        public var events: [Event]?
        public var events_total: Int?
        public var acts: [Act]?
        public var deadlines: [Deadline]?
        public var plan: [PlanItem]?
        public var writs: [WritRecord]?
        public var contacts: Contacts?

        enum CodingKeys: String, CodingKey {
            case g, rid = "id", number, uid, url, client, status, state, instance, category, judge, parties, opponent,
                 next_hearing, result, notes, monitored, last_checked, check_status, check_error, entry_date,
                 decision_date, fi_number, fi_court, court, groups, writ, brief, events, events_total, acts,
                 deadlines, plan, writs, contacts
        }

        public var shortNumber: String {
            let n = (number ?? uid ?? "без номера")
            return n.components(separatedBy: "~").first?.trimmingCharacters(in: .whitespaces) ?? n
        }
        public var isArchive: Bool { (state ?? "") == "Архив" }
        public var hearingDate: Date? { DateParse.any(next_hearing) }
    }

    /// Контакты суда и аппарата судьи по делу (телефонный справочник судов программы на компьютере).
    public struct Contacts: Codable, Hashable {
        public var court: String?
        public var site: String?
        public var address: String?
        public var phones: [String]?
        public var email: String?
        public var staff: [Person]?
        public var updated: String?
    }

    public struct Person: Codable, Hashable {
        public var name: String?
        public var position: String?
        public var phone: String?
        public var room: String?
        public var note: String?
    }

    public struct Writ: Codable, Hashable {
        public var state: String?
        public var title: String?
        public var detail: String?
        public var force: String?
        public var template: String?
        public var immediate: Bool?
    }

    public struct Event: Codable, Hashable {
        public var date: String?
        public var time: String?
        public var name: String?
        public var result: String?
        public var place: String?
    }

    public struct Act: Codable, Hashable { public var name: String?; public var url: String? }

    public struct Deadline: Codable, Hashable, Identifiable {
        public var id: String { g ?? (title ?? "") + (due ?? "") }
        public var g: String?
        public var title: String?
        public var due: String?
        public var base: String?
        public var basis: String?
        public var done: Bool?
        public var note: String?
        public var dueDate: Date? { DateParse.any(due) }
    }

    public struct PlanItem: Codable, Hashable, Identifiable {
        public var id: String { g ?? (text ?? "") }
        public var g: String?
        public var kind: String?
        public var text: String?
        public var due: String?
        public var hearing: String?
        public var done: Bool?
        public var source: String?

        public init(g: String? = nil, kind: String? = nil, text: String? = nil, due: String? = nil, hearing: String? = nil,
                    done: Bool? = nil, source: String? = nil) {
            self.g = g; self.kind = kind; self.text = text; self.due = due; self.hearing = hearing
            self.done = done; self.source = source
        }
    }

    public struct WritRecord: Codable, Hashable, Identifiable {
        public var id: String { g ?? UUID().uuidString }
        public var g: String?
        public var kind: String?
        public var source: String?
        public var requested: String?
        public var way: String?
        public var ref: String?
        public var issued: String?
        public var number: String?
        public var recipient: String?
        public var sent: String?
        public var received: String?
        public var note: String?

        public init(g: String? = nil, kind: String? = nil, source: String? = nil, requested: String? = nil, way: String? = nil,
                    ref: String? = nil, issued: String? = nil, number: String? = nil, recipient: String? = nil,
                    sent: String? = nil, received: String? = nil, note: String? = nil) {
            self.g = g; self.kind = kind; self.source = source; self.requested = requested; self.way = way; self.ref = ref
            self.issued = issued; self.number = number; self.recipient = recipient; self.sent = sent
            self.received = received; self.note = note
        }
    }

    public struct Change: Codable, Hashable, Identifiable {
        public var id: String { (at ?? "") + (text ?? "") }
        public var `case`: String?
        public var at: String?
        public var kind: String?
        public var text: String?
    }

    public struct Appeal: Codable, Hashable, Identifiable {
        public var id: String { number ?? UUID().uuidString }
        public var number: String?
        public var date: String?
        public var court: String?
        public var case_number: String?
        public var kind: String?
        public var status: String?
        public var `case`: String?
    }

    public struct LkItem: Codable, Hashable, Identifiable {
        public var id: String { (number ?? "") + (filed ?? "") + (kind ?? "") }
        public var kind: String?
        public var number: String?
        public var filed: String?
        public var court: String?
        public var status: String?
        public var `case`: String?
    }

    public struct Command: Codable, Hashable, Identifiable {
        public var id: String { g ?? (created ?? "") }
        public var g: String?
        public var kind: String?
        public var args: String?
        public var status: String?
        public var result: String?
        public var created: String?
        public var done: String?

        public init(g: String? = nil, kind: String? = nil, args: String? = nil, status: String? = nil, result: String? = nil,
                    created: String? = nil, done: String? = nil) {
            self.g = g; self.kind = kind; self.args = args; self.status = status; self.result = result
            self.created = created; self.done = done
        }
    }
}

/// Даты программы: «2026-10-05 10:40», «2026-10-05», «05.10.2026», «05.10.2026 10:40».
public enum DateParse {
    static let formats = ["yyyy-MM-dd HH:mm:ss", "yyyy-MM-dd HH:mm", "yyyy-MM-dd", "dd.MM.yyyy HH:mm", "dd.MM.yyyy"]
    static let parsers: [DateFormatter] = formats.map {
        let f = DateFormatter()
        f.locale = Locale(identifier: "ru_RU")
        f.timeZone = TimeZone(identifier: "Europe/Moscow")
        f.dateFormat = $0
        return f
    }

    public static func any(_ s: String?) -> Date? {
        guard let s = s?.trimmingCharacters(in: .whitespaces), !s.isEmpty else { return nil }
        for p in parsers { if let d = p.date(from: s) { return d } }
        return nil
    }

    // A date-only appointment is not a midnight appointment.
    public static func hasKnownTime(_ raw: String?) -> Bool {
        guard let raw = raw, any(raw) != nil else { return false }
        return raw.range(of: #"\b(?:[01]?\d|2[0-3]):[0-5]\d\b"#, options: .regularExpression) != nil
    }

    public static func ru(_ d: Date, time: Bool = true) -> String {
        let f = DateFormatter()
        f.locale = Locale(identifier: "ru_RU")
        f.timeZone = TimeZone(identifier: "Europe/Moscow")
        f.dateFormat = time ? "dd.MM.yyyy HH:mm" : "dd.MM.yyyy"
        return f.string(from: d)
    }
}
