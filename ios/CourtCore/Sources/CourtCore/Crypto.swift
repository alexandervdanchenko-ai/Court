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
        if let r = s.range(of: "k=") { s = String(s[r.upperBound...]) }
        if let amp = s.firstIndex(of: "&") { s = String(s[..<amp]) }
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

public func newGid() -> String {
    UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
}
