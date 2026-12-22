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

/// Параметры Wi-Fi endpoint, которые можно хранить без одноразового кода и pair_token.
public struct WifiEndpoint: Codable, Equatable {
    public let url: URL
    public let pinnedSPKI: String
    public let pcNode: String

    public init(url: URL, pinnedSPKI: String, pcNode: String) throws {
        guard PairInfo.validWifiURL(url) != nil,
              let pin = PairInfo.validSPKIPin(pinnedSPKI),
              PairInfo.validNode(pcNode) else { throw CoreError.badKey }
        self.url = url
        self.pinnedSPKI = pin
        self.pcNode = pcNode
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        try self.init(url: container.decode(URL.self, forKey: .url),
                      pinnedSPKI: container.decode(String.self, forKey: .pinnedSPKI),
                      pcNode: container.decode(String.self, forKey: .pcNode))
    }
}

/// Одноразовый pairing-код живёт только в этом объекте до завершения POST /pair.
public struct WifiPairing {
    public let endpoint: WifiEndpoint
    public let code: String
}

/// Код подключения: ключ шифрования, legacy gist, relay и/или локальный Wi-Fi.
public struct PairInfo {
    public let key: SyncKey
    public let gist: String?
    public let token: String?
    public let version: Int
    public let relay: URL?
    public let activationKey: String?
    public let wifi: WifiPairing?
    /// Публичный user_id бота, не bot token. TDLib создаёт приватный чат с этим peer после авторизации.
    public let telegramBotUserID: Int64?

    public init(_ code: String) throws {
        let text = code.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let components = URLComponents(string: text), components.scheme != nil else {
            key = try SyncKey(pairCode: text)
            gist = nil; token = nil; version = 1; relay = nil; activationKey = nil; wifi = nil
            telegramBotUserID = nil
            return
        }
        guard components.scheme?.lowercased() == "courtmon", components.host?.lowercased() == "pair",
              let items = components.queryItems else { throw CoreError.badKey }
        var values: [String: String] = [:]
        var criticalNames = Set<String>()
        for item in items {
            // URLComponents выполняет percent decoding значения, а не только его поиск по подстроке.
            if ["k", "r", "a", "v", "h", "o", "fp", "n", "tg"].contains(item.name) {
                guard criticalNames.insert(item.name).inserted else { throw CoreError.badKey }
            }
            if let value = item.value { values[item.name] = value }
        }
        guard let encodedKey = values["k"], !encodedKey.isEmpty else { throw CoreError.badKey }
        let parsedKey = try SyncKey(pairCode: encodedKey)
        let parsedGist = values["g"]?.isEmpty == false ? values["g"] : nil
        let parsedToken = values["t"]?.isEmpty == false ? values["t"] : nil
        let parsedVersion = values["v"].map { Int($0) ?? -1 } ?? 1
        var parsedRelay: URL?
        var parsedActivation: String?
        var parsedWifi: WifiPairing?
        let parsedTelegram = values["tg"].flatMap(Self.validTelegramUserID)

        switch parsedVersion {
        case 1:
            guard values["r"] == nil, values["a"] == nil, values["h"] == nil, values["o"] == nil,
                  values["fp"] == nil, values["n"] == nil, values["tg"] == nil else { throw CoreError.badKey }
        case 2:
            let wifiNames = ["h", "o", "fp", "n"]
            let present = wifiNames.filter { values[$0] != nil }
            if !present.isEmpty {
                guard present.count == wifiNames.count,
                      let hostText = values["h"], let hostURL = URL(string: hostText),
                      let endpointURL = Self.validWifiURL(hostURL),
                      let oneTimeCode = values["o"], Self.validOneTimeCode(oneTimeCode),
                      let pin = values["fp"].flatMap(Self.validSPKIPin),
                      let pcNode = values["n"], Self.validNode(pcNode) else { throw CoreError.badKey }
                parsedWifi = WifiPairing(endpoint: try WifiEndpoint(url: endpointURL, pinnedSPKI: pin, pcNode: pcNode),
                                         code: oneTimeCode)
            }

            let hasRelay = values["r"] != nil || values["a"] != nil
            if hasRelay {
                guard let relayText = values["r"], let activation = values["a"], !activation.isEmpty,
                      let relayURL = URL(string: relayText),
                      let relayComponents = URLComponents(url: relayURL, resolvingAgainstBaseURL: false),
                      relayComponents.scheme?.lowercased() == "https", relayComponents.host?.isEmpty == false,
                      relayComponents.user == nil, relayComponents.password == nil,
                      relayComponents.query == nil, relayComponents.fragment == nil else {
                    throw CoreError.badKey
                }
                parsedRelay = relayURL
                parsedActivation = activation
            }
            if values["tg"] != nil, parsedTelegram == nil { throw CoreError.badKey }
            // Relay-only, Wi-Fi-only и Telegram-only — самостоятельные v2-формы.
            guard parsedWifi != nil || parsedRelay != nil || parsedTelegram != nil else { throw CoreError.badKey }
        default:
            throw CoreError.badKey
        }

        key = parsedKey
        gist = parsedGist
        token = parsedToken
        version = parsedVersion
        relay = parsedRelay
        activationKey = parsedActivation
        wifi = parsedWifi
        telegramBotUserID = parsedTelegram
    }

    public static func validTelegramUserID(_ text: String) -> Int64? {
        let bytes = Array(text.utf8)
        guard (1...19).contains(bytes.count), bytes.first != 48,
              bytes.allSatisfy({ (48...57).contains($0) }),
              let value = Int64(text), value > 0 else { return nil }
        return value
    }

    public static func validNode(_ node: String) -> Bool {
        let bytes = Array(node.utf8)
        guard (3...40).contains(bytes.count) else { return false }
        return bytes.allSatisfy {
            (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 95 || $0 == 45
        }
    }

    public static func validSPKIPin(_ text: String) -> String? {
        let bytes = Array(text.utf8)
        guard bytes.count == 64, bytes.allSatisfy({
            (48...57).contains($0) || (65...70).contains($0) || (97...102).contains($0)
        }) else { return nil }
        return text.lowercased()
    }

    public static func validWifiURL(_ url: URL) -> URL? {
        guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.scheme?.lowercased() == "https", components.host?.isEmpty == false,
              components.user == nil, components.password == nil,
              components.query == nil, components.fragment == nil else { return nil }
        return url
    }

    /// base64url без padding либо hex; после декодирования требуется не менее 128 бит энтропии.
    public static func validOneTimeCode(_ text: String) -> Bool {
        let bytes = Array(text.utf8)
        if !bytes.isEmpty, bytes.count % 2 == 0, bytes.count / 2 >= 16,
           bytes.allSatisfy({ (48...57).contains($0) || (65...70).contains($0) || (97...102).contains($0) }) {
            return true
        }
        guard !bytes.isEmpty, bytes.count % 4 != 1,
              bytes.allSatisfy({
                  (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0 == 45 || $0 == 95
              }) else { return false }
        var base64 = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        while base64.utf8.count % 4 != 0 { base64 += "=" }
        guard let decoded = Data(base64Encoded: base64), decoded.count >= 16 else { return false }
        let canonical = decoded.base64EncodedString().replacingOccurrences(of: "=", with: "")
            .replacingOccurrences(of: "+", with: "-").replacingOccurrences(of: "/", with: "_")
        return canonical == text
    }
}
