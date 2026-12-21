import Foundation

/// Строка таблицы карточки дела на сайте суда (движение дела, заседания, документы): ячейки и ключ для сравнения.
public struct SiteRow: Hashable, Codable {
    public let cells: [String]
    public let key: String
    public let date: Date?
    public var text: String { cells.filter { !$0.isEmpty }.joined(separator: " · ") }
}

/// Мониторинг на телефоне: универсальный разбор карточки дела (sudrf.ru, mos-gorsud.ru, кассационные суды) —
/// все строки таблиц, где есть дата. Новые строки по сравнению с прошлой проверкой — изменения по делу.
public enum SitePage {
    static let dateRe = try! NSRegularExpression(pattern: "\\b(\\d{2})\\.(\\d{2})\\.(\\d{4})(?:\\s+(\\d{1,2}):(\\d{2}))?")
    static let rowRe = try! NSRegularExpression(pattern: "<tr\\b[^>]*>(.*?)</tr>", options: [.caseInsensitive, .dotMatchesLineSeparators])
    static let cellRe = try! NSRegularExpression(pattern: "<t[dh]\\b[^>]*>(.*?)</t[dh]>", options: [.caseInsensitive, .dotMatchesLineSeparators])
    static let tagRe = try! NSRegularExpression(pattern: "<[^>]+>", options: [.dotMatchesLineSeparators])
    static let scriptRe = try! NSRegularExpression(pattern: "<(script|style)\\b.*?</\\1>", options: [.caseInsensitive, .dotMatchesLineSeparators])

    /// Текст страницы с учётом кодировки (sudrf.ru — windows-1251).
    public static func decode(_ data: Data, contentType: String?) -> String {
        let head = String(decoding: data.prefix(2048), as: UTF8.self).lowercased()
        let ct = (contentType ?? "").lowercased()
        if ct.contains("1251") || head.contains("windows-1251") || head.contains("charset=cp1251") {
            if let s = String(data: data, encoding: .windowsCP1251) { return s }
        }
        if let s = String(data: data, encoding: .utf8) { return s }
        return String(data: data, encoding: .windowsCP1251) ?? String(decoding: data, as: UTF8.self)
    }

    static func matches(_ re: NSRegularExpression, _ s: String) -> [[String]] {
        let ns = s as NSString
        return re.matches(in: s, range: NSRange(location: 0, length: ns.length)).map { m in
            (0..<m.numberOfRanges).map { i in
                let r = m.range(at: i)
                return r.location == NSNotFound ? "" : ns.substring(with: r)
            }
        }
    }

    static func clean(_ html: String) -> String {
        var s = tagRe.stringByReplacingMatches(in: html, range: NSRange(location: 0, length: (html as NSString).length), withTemplate: " ")
        for (a, b) in [("&nbsp;", " "), ("&quot;", "\""), ("&laquo;", "«"), ("&raquo;", "»"), ("&amp;", "&"), ("&lt;", "<"),
                       ("&gt;", ">"), ("&#171;", "«"), ("&#187;", "»"), ("&#160;", " "), ("\u{00a0}", " ")] {
            s = s.replacingOccurrences(of: a, with: b)
        }
        return s.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
    }

    public static func parseDate(_ s: String) -> Date? {
        guard let m = matches(dateRe, s).first else { return nil }
        var c = DateComponents()
        c.day = Int(m[1]); c.month = Int(m[2]); c.year = Int(m[3])
        c.hour = Int(m[4]) ?? 0; c.minute = Int(m[5]) ?? 0
        var cal = Calendar(identifier: .gregorian)
        cal.timeZone = TimeZone(identifier: "Europe/Moscow")!
        return cal.date(from: c)
    }

    /// Строки таблиц, в которых есть дата.
    public static func rows(_ html: String) -> [SiteRow] {
        let body = scriptRe.stringByReplacingMatches(in: html, range: NSRange(location: 0, length: (html as NSString).length), withTemplate: "")
        var out: [SiteRow] = []
        var seen = Set<String>()
        for m in matches(rowRe, body) {
            let cells = matches(cellRe, m[1]).map { clean($0[1]) }
            guard cells.count >= 2, cells.contains(where: { matches(dateRe, $0).first != nil }) else { continue }
            let key = cells.joined(separator: "|").lowercased().replacingOccurrences(of: " ", with: "")
            guard !seen.contains(key) else { continue }
            seen.insert(key)
            // дата и время могут быть в разных ячейках (sudrf.ru: «Дата» | «Время»)
            var dateText = cells.first(where: { matches(dateRe, $0).first != nil }) ?? ""
            if let i = cells.firstIndex(of: dateText), i + 1 < cells.count,
               cells[i + 1].range(of: "^\\d{1,2}:\\d{2}$", options: .regularExpression) != nil, !dateText.contains(":") {
                dateText += " " + cells[i + 1]
            }
            out.append(SiteRow(cells: cells, key: key, date: parseDate(dateText)))
        }
        return out
    }

    /// Ближайшее судебное заседание по сведениям сайта (строки со словами «заседание», «беседа», «подготовка»).
    public static func nextHearing(_ rows: [SiteRow], now: Date = Date()) -> (Date, String)? {
        rows.compactMap { r -> (Date, String)? in
            guard let d = r.date, d > now,
                  r.text.range(of: "заседан|беседа|подготовк|предварительн", options: [.regularExpression, .caseInsensitive]) != nil
            else { return nil }
            return (d, r.text)
        }.min { $0.0 < $1.0 }
    }

    /// Похоже ли на страницу с проверкой (капча, защита от роботов) вместо карточки дела.
    public static func isBlocked(_ html: String, rows: [SiteRow]) -> Bool {
        rows.isEmpty || html.range(of: "captcha|проверочный код|подтвердите, что вы не робот", options: [.regularExpression, .caseInsensitive]) != nil && rows.count < 2
    }
}

/// Сведения о проверках дела с телефона (хранятся на телефоне).
public struct CaseWatch: Codable {
    public var baseline: Set<String> = []
    public var lastCheck: Date?
    public var lastError: String?
    public var news: [String] = []
    public var siteHearing: String?
    public init() {}
}

/// Новые строки карточки по сравнению с прошлой проверкой; первая проверка лишь запоминает текущее состояние.
/// known — события, которые уже есть в данных программы (дата + наименование): о них не сообщается.
public func diffRows(_ rows: [SiteRow], watch: inout CaseWatch, known: [(String, String)]) -> [SiteRow] {
    let keys = Set(rows.map { $0.key })
    defer { watch.baseline.formUnion(keys) }
    if watch.baseline.isEmpty { return [] }
    return rows.filter { r in
        guard !watch.baseline.contains(r.key) else { return false }
        let low = r.text.lowercased()
        return !known.contains { d, n in !d.isEmpty && low.contains(d) && !n.isEmpty && low.contains(n.lowercased()) }
    }
}

/// Код подключения: ключ шифрования, старый gist и (для v2) HTTPS relay с activation key.
public struct PairInfo {
    public let key: SyncKey
    public let gist: String?
    public let token: String?
    public let version: Int
    public let relay: URL?
    public let activationKey: String?

    public init(_ code: String) throws {
        let text = code.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let components = URLComponents(string: text), components.scheme != nil else {
            key = try SyncKey(pairCode: text)
            gist = nil; token = nil; version = 1; relay = nil; activationKey = nil
            return
        }
        guard components.scheme?.lowercased() == "courtmon", components.host?.lowercased() == "pair",
              let items = components.queryItems else { throw CoreError.badKey }
        var values: [String: String] = [:]
        var criticalNames = Set<String>()
        for item in items {
            // URLComponents выполняет percent decoding значения, а не только его поиск по подстроке.
            if ["k", "r", "a", "v"].contains(item.name) {
                guard criticalNames.insert(item.name).inserted else { throw CoreError.badKey }
            }
            if let value = item.value { values[item.name] = value }
        }
        guard let encodedKey = values["k"], !encodedKey.isEmpty else { throw CoreError.badKey }
        key = try SyncKey(pairCode: encodedKey)
        gist = values["g"]?.isEmpty == false ? values["g"] : nil
        token = values["t"]?.isEmpty == false ? values["t"] : nil
        let parsedVersion = values["v"].map { Int($0) ?? -1 } ?? 1
        version = parsedVersion
        switch parsedVersion {
        case 1:
            guard values["r"] == nil, values["a"] == nil else { throw CoreError.badKey }
            relay = nil; activationKey = nil
        case 2:
            guard let relayText = values["r"], let activation = values["a"], !activation.isEmpty,
                  let relayURL = URL(string: relayText),
                  let relayComponents = URLComponents(url: relayURL, resolvingAgainstBaseURL: false),
                  relayComponents.scheme?.lowercased() == "https", relayComponents.host?.isEmpty == false,
                  relayComponents.user == nil, relayComponents.password == nil,
                  relayComponents.query == nil, relayComponents.fragment == nil else {
                throw CoreError.badKey
            }
            relay = relayURL
            activationKey = activation
        default:
            throw CoreError.badKey
        }
    }
}
