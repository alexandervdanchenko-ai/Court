import CourtCore
import Foundation

/// Канал связи через интернет: секретный gist на GitHub. Снимок — файл snapshot.txt (base64 зашифрованных данных),
/// правки телефона — файл journal-<узел>.jsonl (полное содержимое журнала, хранящегося на телефоне).
enum GistChannel {
    static let api = URL(string: "https://api.github.com/gists/")!

    static func localJournalFolder() -> URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("gist", isDirectory: true)
        try? FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        return base
    }

    static func request(_ url: URL, token: String?, method: String = "GET", body: Data? = nil) -> URLRequest {
        var r = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 60)
        r.httpMethod = method
        r.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
        r.setValue("2022-11-28", forHTTPHeaderField: "X-GitHub-Api-Version")
        r.setValue("CourtMonitor-iOS", forHTTPHeaderField: "User-Agent")
        if let t = token, !t.isEmpty { r.setValue("Bearer \(t)", forHTTPHeaderField: "Authorization") }
        if let b = body { r.httpBody = b; r.setValue("application/json", forHTTPHeaderField: "Content-Type") }
        return r
    }

    static func readSnapshot(gist: String, token: String?, key: SyncKey) async throws -> MobileSnapshot {
        let (data, resp) = try await URLSession.shared.data(for: request(api.appendingPathComponent(gist), token: token))
        guard (resp as? HTTPURLResponse)?.statusCode == 200,
              let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              let files = obj["files"] as? [String: Any],
              let f = files["snapshot.txt"] as? [String: Any] else {
            throw CoreError.noSnapshot
        }
        var text = f["content"] as? String ?? ""
        if (f["truncated"] as? Bool) == true || text.isEmpty, let raw = f["raw_url"] as? String, let u = URL(string: raw) {
            let (d, _) = try await URLSession.shared.data(for: request(u, token: nil))
            text = String(decoding: d, as: UTF8.self)
        }
        guard let blob = Data(base64Encoded: text.trimmingCharacters(in: .whitespacesAndNewlines)) else {
            throw CoreError.badData("снимок в gist")
        }
        return try decodeMobileSnapshot(blob, key: key)
    }

    static func uploadJournal(gist: String, token: String?, node: String, file: URL) async throws {
        guard let t = token, !t.isEmpty else { throw CoreError.badData("в коде подключения нет токена для отправки правок") }
        let content = try String(contentsOf: file, encoding: .ascii)
        let body = try JSONSerialization.data(withJSONObject: ["files": ["journal-\(node).jsonl": ["content": content]]])
        let (_, resp) = try await URLSession.shared.data(for: request(api.appendingPathComponent(gist), token: t, method: "PATCH", body: body))
        let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
        guard code == 200 else { throw CoreError.badData("GitHub ответил кодом \(code)") }
    }
}
