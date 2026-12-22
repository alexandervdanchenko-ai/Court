import CourtCore
import CryptoKit
import Foundation

enum RelayError: Error, LocalizedError {
    case network
    case unauthorized
    case accessDenied
    case licenseLocked
    case journalBaseMismatch
    case invalidLicense
    case invalidResponse
    case invalidSnapshot
    case tooLarge
    case redirectRejected
    case httpStatus(Int)

    var errorDescription: String? {
        switch self {
        case .network: return "Сервер relay недоступен. Локальные данные и очередь сохранены."
        case .unauthorized: return "Relay отклонил ключ активации. Локальные данные и очередь сохранены."
        case .accessDenied: return "Доступ к relay запрещён. Локальные данные и очередь сохранены."
        case .licenseLocked: return "Лицензия relay заблокирована. Локальные данные и очередь сохранены."
        case .journalBaseMismatch: return "Relay сообщил journal_base_mismatch. Пакет остановлен без изменения base_seq; нужна синхронизация состояния на компьютере."
        case .invalidLicense: return "Relay вернул лицензию с неверной подписью или чужим install_id."
        case .invalidResponse: return "Relay вернул недействительный ответ."
        case .invalidSnapshot: return "Relay не вернул ни одного действительного v2-снимка."
        case .tooLarge: return "Ответ relay превышает допустимый размер."
        case .redirectRejected: return "Relay попытался выполнить redirect; запрос с учётными данными остановлен."
        case .httpStatus(let code): return "Relay вернул HTTP \(code). Локальные данные и очередь сохранены."
        }
    }
}

enum RelaySendResult {
    case journal(entryID: String, nextCursor: Int64)
    case command(commandID: String, sequence: Int64)
}

private final class RelayNoRedirectDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        // Никаких redirect для relay: это исключает перенос Authorization/Idempotency-Key на другой origin.
        completionHandler(nil)
    }
}

/// Тонкий HTTPS-клиент серверного relay. Он не ведёт журналов и не включает тела ответов в ошибки.
struct RelayClient {
    private static let responseLimit = 64 * 1024 * 1024
    private static let smallResponseLimit = 2 * 1024 * 1024
    private static let snapshotBlobLimit = 24 * 1024 * 1024
    private static let aggregateBlobLimit = 32 * 1024 * 1024
    private static let snapshotItemsLimit = 32
    private static let sharedSession: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.httpCookieStorage = nil
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 60
        return URLSession(configuration: configuration, delegate: RelayNoRedirectDelegate(), delegateQueue: nil)
    }()

    let baseURL: URL
    let key: SyncKey
    let installID: String
    let activationKey: String
    let node: String
    private let session: URLSession

    init(baseURL: URL, key: SyncKey, installID: String, activationKey: String, node: String) {
        self.baseURL = baseURL
        self.key = key
        self.installID = installID
        self.activationKey = activationKey
        self.node = node
        session = Self.sharedSession
    }

    /// Сначала activate + проверка подписанного install_id, затем sealed heartbeat. Только после этого Store активирует relay.
    func activate() async throws -> LicenseInfo {
        let info = try await licenseExchange(path: "/api/activate")
        try await heartbeat(role: info.role)
        return info
    }

    func refreshLicense() async throws -> LicenseInfo {
        try await licenseExchange(path: "/api/license")
    }

    private func licenseExchange(path: String) async throws -> LicenseInfo {
        let body = try JSONSerialization.data(withJSONObject: [
            "key": activationKey,
            "install_id": installID,
            "machine_info": ["platform": "iOS", "node_id": node],
        ], options: [.sortedKeys])
        let request = try self.request(path: path, method: "POST", body: body, sync: false)
        let (data, response) = try await perform(request, limit: Self.smallResponseLimit)
        try requireSuccess(response, data: data)
        guard let envelope = try? JSONDecoder().decode(LicenseResponse.self, from: data),
              var info = License.verify(blob: envelope.license),
              let signedInstallID = info.installID, signedInstallID == installID else {
            throw RelayError.invalidLicense
        }
        if let roleBlob = envelope.role {
            guard let role = RoleInfo.verify(blob: roleBlob, firmID: info.firmID) else {
                throw RelayError.invalidLicense
            }
            info.role = role
        } else {
            info.role = nil
        }
        return info
    }

    func heartbeat(role: RoleInfo?) async throws {
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "unknown"
        let sealed = try RelayHeartbeat.sealed(
            node: node, version: version, now: Date(), key: key,
            installID: installID, device: "phone", role: role?.heartbeat(installID: installID))
        let body = try JSONSerialization.data(withJSONObject: ["node_id": node, "heartbeat": sealed], options: [.sortedKeys])
        var request = try self.request(path: "/api/sync/node", method: "PUT", body: body, sync: true)
        request.setValue(UUID().uuidString, forHTTPHeaderField: "Idempotency-Key")
        let (data, response) = try await perform(request, limit: Self.smallResponseLimit)
        try requireSuccess(response, data: data)
        guard let result = try? JSONDecoder().decode(NodeResponse.self, from: data), result.node_id == node else {
            throw RelayError.invalidResponse
        }
    }

    /// Конверт лишь доставляет bytes: доверие возникает после SHA-256, AES-GCM и внутренней v2-проверки автора.
    func readSnapshots() async throws -> [MobileSnapshot] {
        let request = try self.request(path: "/api/sync/snapshot", method: "GET", body: nil, sync: true)
        let (data, response) = try await perform(request, limit: Self.responseLimit)
        try requireSuccess(response, data: data)
        guard let envelope = try? JSONDecoder().decode(SnapshotResponse.self, from: data) else {
            throw RelayError.invalidResponse
        }
        guard envelope.items.count <= Self.snapshotItemsLimit else { throw RelayError.tooLarge }
        var snapshots: [MobileSnapshot] = []
        var aggregate = 0
        for item in envelope.items {
            do {
                let blob = try StrictBase64.decode(item.blob_b64, maxBytes: Self.snapshotBlobLimit)
                aggregate += blob.count
                guard aggregate <= Self.aggregateBlobLimit else { throw RelayError.tooLarge }
                let digest = SHA256.hash(data: blob).map { String(format: "%02x", $0) }.joined()
                guard item.sha256.count == 64, item.sha256.lowercased() == digest else {
                    throw RelayError.invalidSnapshot
                }
                var decoded = try decodeMobileSnapshot(blob, key: key)
                let stamp = try RelaySnapshotPolicy.stamp(for: decoded.snapshot, envelopeNode: item.node_id)
                decoded.relayStamp = stamp
                decoded.channel = .relay
                // Лицензия ПК не управляет блокировкой телефона; activation license имеет приоритет в Store.
                if decoded.license?.installID != installID { decoded.license = nil }
                snapshots.append(decoded)
            } catch {
                if let relayError = error as? RelayError, case .tooLarge = relayError { throw relayError }
                continue
            }
        }
        if snapshots.isEmpty && !envelope.items.isEmpty { throw RelayError.invalidSnapshot }
        return snapshots
    }

    func send(_ packet: RelayPacket) async throws -> RelaySendResult {
        let path = packet.kind == .journal ? "/api/sync/journal" : "/api/sync/commands"
        var request = try self.request(path: path, method: "POST", body: packet.body, sync: true)
        request.setValue(packet.idempotencyKey, forHTTPHeaderField: "Idempotency-Key")
        let (data, response) = try await perform(request, limit: Self.smallResponseLimit)
        try requireSuccess(response, data: data)
        switch packet.kind {
        case .journal:
            guard let result = try? JSONDecoder().decode(JournalResponse.self, from: data),
                  result.accepted.contains(where: { $0.entry_id == packet.entry.eid && $0.seq > 0 }),
                  result.next_cursor >= packet.baseSeq else { throw RelayError.invalidResponse }
            return .journal(entryID: packet.entry.eid, nextCursor: result.next_cursor)
        case .command:
            guard let result = try? JSONDecoder().decode(CommandResponse.self, from: data),
                  result.command_id == packet.entry.commandID, result.seq > 0 else {
                throw RelayError.invalidResponse
            }
            return .command(commandID: result.command_id, sequence: result.seq)
        }
    }

    private func request(path: String, method: String, body: Data?, sync: Bool) throws -> URLRequest {
        guard var components = URLComponents(url: baseURL, resolvingAgainstBaseURL: false),
              components.scheme?.lowercased() == "https", components.host?.isEmpty == false,
              components.user == nil, components.password == nil else { throw RelayError.invalidResponse }
        let root = components.path.hasSuffix("/") ? String(components.path.dropLast()) : components.path
        components.path = root + path
        components.query = nil
        components.fragment = nil
        guard let url = components.url else { throw RelayError.invalidResponse }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.httpMethod = method
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if let body = body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if sync {
            request.setValue("Bearer \(activationKey)", forHTTPHeaderField: "Authorization")
            request.setValue(installID, forHTTPHeaderField: "X-CourtMon-Install-Id")
        }
        return request
    }

    private func perform(_ request: URLRequest, limit: Int) async throws -> (Data, HTTPURLResponse) {
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else { throw RelayError.invalidResponse }
            guard Self.sameOrigin(request.url, http.url) else { throw RelayError.redirectRejected }
            if (300...399).contains(http.statusCode) { throw RelayError.redirectRejected }
            if http.expectedContentLength > Int64(limit) || data.count > limit { throw RelayError.tooLarge }
            return (data, http)
        } catch let error as RelayError {
            throw error
        } catch {
            throw RelayError.network
        }
    }

    private func requireSuccess(_ response: HTTPURLResponse, data: Data) throws {
        let code = serverCode(data)
        if code == "journal_base_mismatch" { throw RelayError.journalBaseMismatch }
        if response.statusCode == 401 { throw RelayError.unauthorized }
        if response.statusCode == 403 {
            if code == "license_locked" { throw RelayError.licenseLocked }
            throw RelayError.accessDenied
        }
        if code == "license_locked" { throw RelayError.licenseLocked }
        if code == "access_denied" { throw RelayError.accessDenied }
        guard (200...299).contains(response.statusCode) else { throw RelayError.httpStatus(response.statusCode) }
    }

    private func serverCode(_ data: Data) -> String? {
        guard data.count <= Self.smallResponseLimit,
              let json = try? JSONSerialization.jsonObject(with: data),
              let object = json as? [String: Any] else { return nil }
        return (object["error"] as? String) ?? (object["code"] as? String)
    }

    private static func sameOrigin(_ lhs: URL?, _ rhs: URL?) -> Bool {
        guard let lhs = lhs, let rhs = rhs,
              let a = URLComponents(url: lhs, resolvingAgainstBaseURL: false),
              let b = URLComponents(url: rhs, resolvingAgainstBaseURL: false) else { return false }
        return a.scheme?.lowercased() == "https" && b.scheme?.lowercased() == "https"
            && a.host?.lowercased() == b.host?.lowercased() && (a.port ?? 443) == (b.port ?? 443)
    }
}

private struct LicenseResponse: Decodable {
    var license: String
    var role: String?
}

private struct NodeResponse: Decodable {
    var node_id: String
}

private struct SnapshotResponse: Decodable {
    struct Item: Decodable {
        var node_id: String
        var sha256: String
        var blob_b64: String
    }
    var items: [Item]
}

private struct JournalResponse: Decodable {
    struct Accepted: Decodable {
        var entry_id: String
        var seq: Int64
    }
    var accepted: [Accepted]
    var next_cursor: Int64
}

private struct CommandResponse: Decodable {
    var command_id: String
    var seq: Int64
    var duplicate: Bool
}
