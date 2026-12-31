import Foundation

/// Правки с телефона — записи журнала в том же формате, что у программы на компьютере:
/// {"t": таблица, "g": gid записи, "ts": мс, "n": узел, "v": {поле: значение}} или {"d": 1} для удаления.
/// Ссылки на другие записи передаются их gid (например, case_id = gid дела).
public struct JournalWriter {
    public let node: String
    public let key: SyncKey
    public let file: URL
    private static var lastTs: Int64 = 0

    public init(node: String, key: SyncKey, folder: URL) {
        self.node = node
        self.key = key
        self.file = folder.appendingPathComponent("journal", isDirectory: true).appendingPathComponent("\(node).jsonl")
    }

    public static func timestamp() -> Int64 {
        let now = Int64(Date().timeIntervalSince1970 * 1000)
        lastTs = max(now, lastTs + 1)
        return lastTs
    }

    public func update(_ table: String, gid: String, values: [String: Any]) -> [String: Any] {
        ["t": table, "g": gid, "ts": JournalWriter.timestamp(), "n": node, "v": values]
    }

    public func delete(_ table: String, gid: String) -> [String: Any] {
        ["t": table, "g": gid, "ts": JournalWriter.timestamp(), "n": node, "d": 1]
    }

    /// Дописать записи в журнал телефона (с согласованием доступа к файлу облачного хранилища).
    /// Возвращает размер файла после записи (по нему видно, применил ли компьютер правку).
    @discardableResult
    public func append(_ entries: [[String: Any]]) throws -> Int {
        let text = try entries.map { try key.journalLine($0) + "\n" }.joined()
        guard let data = text.data(using: .ascii) else { throw CoreError.badData("кодировка журнала") }
        var size = 0
        var coordError: NSError?
        var writeError: Error?
        NSFileCoordinator().coordinate(writingItemAt: file, options: .forMerging, error: &coordError) { url in
            do {
                try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                if !FileManager.default.fileExists(atPath: url.path) {
                    try data.write(to: url)
                } else {
                    let h = try FileHandle(forWritingTo: url)
                    try h.seekToEnd()
                    try h.write(contentsOf: data)
                    try h.close()
                }
                size = (try FileManager.default.attributesOfItem(atPath: url.path)[.size] as? Int) ?? 0
            } catch {
                writeError = error
            }
        }
        if let e = coordError ?? writeError { throw e }
        return size
    }
}
