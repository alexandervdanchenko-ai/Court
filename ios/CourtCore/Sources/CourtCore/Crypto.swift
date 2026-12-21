import CryptoKit
import Foundation

public enum CoreError: Error, LocalizedError {
    case badKey
    case badData(String)
    case noFolder
    case noSnapshot

    public var errorDescription: String? {
        switch self {
        case .badKey: return "Код подключения не распознан. Отсканируйте QR-код из программы на компьютере (Настройки → Совместная работа → «Подключить iPhone»)."
        case .badData(let s): return "Данные не прочитаны: \(s)"
        case .noFolder: return "Не выбрана общая папка синхронизации."
        case .noSnapshot: return "В общей папке ещё нет данных для телефона. На компьютере включите совместную работу и дождитесь синхронизации."
        }
    }
}

/// Ключ шифрования общей папки (тот же, что у программы на компьютере).
public struct SyncKey {
    public let key: SymmetricKey
    public let raw: Data

    /// Код из QR: «courtmon://pair?k=<base64url>» или сам ключ base64url.
    public init(pairCode: String) throws {
        var s = pairCode.trimmingCharacters(in: .whitespacesAndNewlines)
        if let components = URLComponents(string: s), let items = components.queryItems {
            guard let encoded = items.first(where: { $0.name == "k" })?.value, !encoded.isEmpty else {
                throw CoreError.badKey
            }
            s = encoded
        } else if let r = s.range(of: "k=") {
            s = String(s[r.upperBound...])
            if let amp = s.firstIndex(of: "&") { s = String(s[..<amp]) }
        }
        s = s.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        while s.count % 4 != 0 { s += "=" }
        guard let d = Data(base64Encoded: s), d.count == 32 else { throw CoreError.badKey }
        raw = d
        key = SymmetricKey(data: d)
    }

    /// Расшифровать: 12 байт nonce + шифртекст + 16 байт тега.
    public func open(_ blob: Data) throws -> Data {
        do {
            let box = try AES.GCM.SealedBox(combined: blob)
            return try AES.GCM.open(box, using: key)
        } catch {
            throw CoreError.badData("неверный ключ или повреждённый файл")
        }
    }

    public func seal(_ data: Data) throws -> Data {
        let box = try AES.GCM.seal(data, using: key)
        guard let c = box.combined else { throw CoreError.badData("шифрование") }
        return c
    }

    /// Строка журнала: base64(nonce + шифртекст + тег) от JSON записи.
    public func journalLine(_ entry: [String: Any]) throws -> String {
        let json = try JSONSerialization.data(withJSONObject: entry, options: [.sortedKeys])
        return try seal(json).base64EncodedString()
    }

    public func readJournalLine(_ line: String) throws -> [String: Any] {
        guard let d = Data(base64Encoded: line.trimmingCharacters(in: .whitespacesAndNewlines)) else {
            throw CoreError.badData("строка журнала")
        }
        let obj = try JSONSerialization.jsonObject(with: try open(d))
        guard let dict = obj as? [String: Any] else { throw CoreError.badData("запись журнала") }
        return dict
    }
}

/// Распаковка raw DEFLATE (zlib без заголовка) — формат снимка программы.
public func inflateRaw(_ data: Data) throws -> Data {
    do {
        return try (data as NSData).decompressed(using: .zlib) as Data
    } catch {
        throw CoreError.badData("сжатие")
    }
}

public func decodeSnapshot(_ blob: Data, key: SyncKey) throws -> Snapshot {
    let json = try inflateRaw(try key.open(blob))
    do {
        return try JSONDecoder().decode(Snapshot.self, from: json)
    } catch {
        throw CoreError.badData("формат снимка: \(error)")
    }
}

/// Канонический base64 для relay-конвертов: без whitespace, нестандартного алфавита или лишнего padding.
public enum StrictBase64 {
    public static func decode(_ text: String, maxBytes: Int) throws -> Data {
        guard maxBytes >= 0, !text.isEmpty, text.utf8.count % 4 == 0 else {
            throw CoreError.badData("base64")
        }
        let maxCharacters = ((maxBytes + 2) / 3) * 4 + 4
        guard text.utf8.count <= maxCharacters else { throw CoreError.badData("превышен размер данных") }
        let bytes = Array(text.utf8)
        let padding = bytes.suffix(2).reduce(into: 0) { result, byte in
            if byte == 61 { result += 1 } // '='
        }
        guard padding <= 2 else { throw CoreError.badData("base64") }
        for (index, byte) in bytes.enumerated() {
            let alphabet = (65...90).contains(byte) || (97...122).contains(byte)
                || (48...57).contains(byte) || byte == 43 || byte == 47
            let validPadding = byte == 61 && index >= bytes.count - padding
            guard alphabet || validPadding else { throw CoreError.badData("base64") }
        }
        guard let data = Data(base64Encoded: text, options: []), data.count <= maxBytes,
              data.base64EncodedString() == text else { throw CoreError.badData("base64") }
        return data
    }
}

public func newGid() -> String {
    UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
}
