import CourtCore
import CryptoKit
import Foundation
import Security

enum WifiChannelError: Error, LocalizedError {
    case network
    case unauthorized
    case accessDenied
    case licenseLocked
    case invalidResponse
    case invalidSnapshot
    case tooLarge
    case redirectRejected
    case httpStatus(Int)

    var errorDescription: String? {
        switch self {
        case .network: return "Компьютер недоступен по Wi-Fi. Локальные данные и очередь сохранены."
        case .unauthorized: return "Wi-Fi pairing отозван или недействителен. Отсканируйте новый QR; очередь сохранена."
        case .accessDenied: return "Доступ по Wi-Fi запрещён. Локальные данные и очередь сохранены."
        case .licenseLocked: return "Лицензия заблокирована. Переключение канала не используется для обхода блокировки."
        case .invalidResponse: return "Компьютер вернул недействительный Wi-Fi ответ."
        case .invalidSnapshot: return "Wi-Fi снимок не прошёл проверку заголовков, SHA-256 или внутренних v2-полей."
        case .tooLarge: return "Wi-Fi ответ превышает допустимый размер."
        case .redirectRejected: return "Wi-Fi endpoint попытался выполнить redirect; запрос остановлен."
        case .httpStatus(let code): return "Wi-Fi endpoint вернул HTTP \(code). Локальные данные и очередь сохранены."
        }
    }
}

/// Локальный HTTPS клиент. Секреты нигде не выводятся: ошибки содержат только категорию/HTTP status.
final class WifiChannel {
    private static let snapshotLimit = 64 * 1024 * 1024
    private static let smallResponseLimit = 2 * 1024 * 1024

    let endpoint: WifiEndpoint
    private let key: SyncKey
    private let node: String
    private let pairToken: String?
    private let session: URLSession

    init(endpoint: WifiEndpoint, key: SyncKey, node: String, pairToken: String?) throws {
        guard let pin = Self.hexData(endpoint.pinnedSPKI) else { throw CoreError.badKey }
        self.endpoint = endpoint
        self.key = key
        self.node = node
        self.pairToken = pairToken
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.urlCredentialStorage = nil
        configuration.httpCookieStorage = nil
        configuration.timeoutIntervalForRequest = 30
        configuration.timeoutIntervalForResource = 60
        self.session = URLSession(configuration: configuration,
                                  delegate: WifiPinnedSessionDelegate(pinnedSPKI: pin), delegateQueue: nil)
    }

    deinit {
        session.invalidateAndCancel()
    }

    /// POST /pair не отправляет firm key и не использует activation key как Wi-Fi credential.
    func pair(code: String, name: String = "iPhone") async throws -> String {
        let body = try JSONSerialization.data(withJSONObject: [
            "code": code,
            "node_id": node,
            "name": name,
        ], options: [.sortedKeys])
        let request = try self.request(path: "/pair", method: "POST", body: body, authorized: false)
        let (data, response) = try await perform(request, limit: Self.smallResponseLimit)
        try requireSuccess(response, data: data)
        guard response.statusCode == 200,
              let result = try? JSONDecoder().decode(PairResponse.self, from: data),
              result.protocolVersion == 2, result.pc_node == endpoint.pcNode,
              Self.validPairToken(result.pair_token) else { throw WifiChannelError.invalidResponse }
        return result.pair_token
    }

    /// nil означает настоящий 204. Обязательные headers нужны только для ответа 200 с ciphertext.
    func readSnapshot(after: Int64) async throws -> MobileSnapshot? {
        guard after >= 0 else { throw WifiChannelError.invalidResponse }
        let request = try self.request(path: "/snapshot", method: "GET", body: nil, authorized: true,
                                       query: [URLQueryItem(name: "after", value: String(after))])
        let (data, response) = try await perform(request, limit: Self.snapshotLimit)
        if response.statusCode == 204 {
            guard data.isEmpty else { throw WifiChannelError.invalidResponse }
            return nil
        }
        try requireSuccess(response, data: data)
        let contentType = response.value(forHTTPHeaderField: "Content-Type")?
            .components(separatedBy: ";").first?.trimmingCharacters(in: .whitespaces).lowercased()
        guard response.statusCode == 200, contentType == "application/octet-stream" else {
            throw WifiChannelError.invalidResponse
        }
        do {
            let headers = try WifiSnapshotHeaders(
                node: response.value(forHTTPHeaderField: "X-CourtMon-Node"),
                sequence: response.value(forHTTPHeaderField: "X-CourtMon-Snapshot-Seq"),
                sha256: response.value(forHTTPHeaderField: "X-CourtMon-SHA256"))
            try headers.validateCiphertext(data, maxBytes: Self.snapshotLimit)
            var decoded = try decodeMobileSnapshot(data, key: key)
            decoded.relayStamp = try headers.stamp(for: decoded.snapshot, expectedNode: endpoint.pcNode)
            decoded.channel = .wifi
            // Подписанная activation license телефона хранится отдельно; лицензия ПК её не заменяет.
            decoded.license = nil
            return decoded
        } catch let error as WifiChannelError {
            throw error
        } catch {
            throw WifiChannelError.invalidSnapshot
        }
    }

    func send(_ packet: RelayPacket) async throws -> WifiSendResult {
        let path: String
        let body: Data
        switch packet.kind {
        case .journal:
            path = "/journal"
            body = try WifiPacketPolicy.journalBody(for: packet)
        case .command:
            path = "/commands"
            body = try WifiPacketPolicy.commandBody(for: packet)
        }
        var request = try self.request(path: path, method: "POST", body: body, authorized: true)
        // Тот же ключ, что и для relay: packet UUID для journal, command gid для command.
        request.setValue(packet.idempotencyKey, forHTTPHeaderField: "Idempotency-Key")
        let (data, response) = try await perform(request, limit: Self.smallResponseLimit)
        try requireSuccess(response, data: data)
        if packet.kind == .journal {
            guard response.statusCode == 200 else { throw WifiChannelError.invalidResponse }
        } else {
            guard response.statusCode == 200 || response.statusCode == 201 else { throw WifiChannelError.invalidResponse }
        }
        switch packet.kind {
        case .journal: return try WifiPacketPolicy.journalResult(data: data, packet: packet)
        case .command: return try WifiPacketPolicy.commandResult(data: data, packet: packet)
        }
    }

    private func request(path: String, method: String, body: Data?, authorized: Bool,
                         query: [URLQueryItem]? = nil) throws -> URLRequest {
        guard var components = PairInfo.validWifiURL(endpoint.url).flatMap({
            URLComponents(url: $0, resolvingAgainstBaseURL: false)
        }) else { throw WifiChannelError.invalidResponse }
        let root = components.path.hasSuffix("/") ? String(components.path.dropLast()) : components.path
        components.path = root + path
        components.queryItems = query
        components.fragment = nil
        guard let url = components.url else { throw WifiChannelError.invalidResponse }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 30)
        request.httpMethod = method
        request.setValue(body == nil ? "application/octet-stream" : "application/json", forHTTPHeaderField: "Accept")
        if let body = body {
            request.httpBody = body
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if authorized {
            guard let pairToken = pairToken, Self.validPairToken(pairToken) else { throw WifiChannelError.unauthorized }
            request.setValue("Bearer \(pairToken)", forHTTPHeaderField: "Authorization")
        }
        return request
    }

    private func perform(_ request: URLRequest, limit: Int) async throws -> (Data, HTTPURLResponse) {
        do {
            let (data, response) = try await session.data(for: request)
            guard let http = response as? HTTPURLResponse else { throw WifiChannelError.invalidResponse }
            guard Self.sameOrigin(request.url, http.url) else { throw WifiChannelError.redirectRejected }
            if (300...399).contains(http.statusCode) { throw WifiChannelError.redirectRejected }
            if http.expectedContentLength > Int64(limit) || data.count > limit { throw WifiChannelError.tooLarge }
            return (data, http)
        } catch let error as WifiChannelError {
            throw error
        } catch {
            throw WifiChannelError.network
        }
    }

    private func requireSuccess(_ response: HTTPURLResponse, data: Data) throws {
        let code = Self.serverCode(data)
        if response.statusCode == 401 { throw WifiChannelError.unauthorized }
        if response.statusCode == 403 {
            if code == "license_locked" { throw WifiChannelError.licenseLocked }
            throw WifiChannelError.accessDenied
        }
        if code == "license_locked" { throw WifiChannelError.licenseLocked }
        if code == "access_denied" { throw WifiChannelError.accessDenied }
        guard (200...299).contains(response.statusCode) else { throw WifiChannelError.httpStatus(response.statusCode) }
    }

    private static func serverCode(_ data: Data) -> String? {
        guard data.count <= smallResponseLimit,
              let json = try? JSONSerialization.jsonObject(with: data),
              let object = json as? [String: Any] else { return nil }
        return (object["error"] as? String) ?? (object["code"] as? String)
    }

    private static func validPairToken(_ token: String) -> Bool {
        let bytes = Array(token.utf8)
        return (32...512).contains(bytes.count) && bytes.allSatisfy { $0 > 32 && $0 < 127 }
    }

    private static func sameOrigin(_ lhs: URL?, _ rhs: URL?) -> Bool {
        guard let lhs = lhs, let rhs = rhs,
              let a = URLComponents(url: lhs, resolvingAgainstBaseURL: false),
              let b = URLComponents(url: rhs, resolvingAgainstBaseURL: false) else { return false }
        return a.scheme?.lowercased() == "https" && b.scheme?.lowercased() == "https"
            && a.host?.lowercased() == b.host?.lowercased() && (a.port ?? 443) == (b.port ?? 443)
    }

    private static func hexData(_ text: String) -> Data? {
        guard PairInfo.validSPKIPin(text) != nil else { return nil }
        var result = Data()
        var index = text.startIndex
        while index < text.endIndex {
            let next = text.index(index, offsetBy: 2)
            guard let byte = UInt8(text[index..<next], radix: 16) else { return nil }
            result.append(byte)
            index = next
        }
        return result
    }
}

private struct PairResponse: Decodable {
    var pair_token: String
    var pc_node: String
    var protocolVersion: Int

    enum CodingKeys: String, CodingKey {
        case pair_token, pc_node
        case protocolVersion = "protocol"
    }
}

/// Redirect и server-trust обрабатываются только этим session delegate; RelayClient использует другой delegate.
private final class WifiPinnedSessionDelegate: NSObject, URLSessionTaskDelegate {
    private let pinnedSPKI: Data

    init(pinnedSPKI: Data) {
        self.pinnedSPKI = pinnedSPKI
    }

    func urlSession(_ session: URLSession, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        answer(challenge, completionHandler: completionHandler)
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didReceive challenge: URLAuthenticationChallenge,
                    completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        answer(challenge, completionHandler: completionHandler)
    }

    private func answer(_ challenge: URLAuthenticationChallenge,
                        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void) {
        guard challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust else {
            completionHandler(.performDefaultHandling, nil)
            return
        }
        guard let trust = challenge.protectionSpace.serverTrust,
              WifiPinnedTrust.evaluate(trust, pinnedSPKI: pinnedSPKI) else {
            completionHandler(.cancelAuthenticationChallenge, nil)
            return
        }
        completionHandler(.useCredential, URLCredential(trust: trust))
    }

    func urlSession(_ session: URLSession, task: URLSessionTask,
                    willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest,
                    completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

private enum WifiPinnedTrust {
    static func evaluate(_ trust: SecTrust, pinnedSPKI: Data, now: Date = Date()) -> Bool {
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate],
              let certificate = chain.first,
              let spki = WifiSPKI.der(for: certificate),
              Data(SHA256.hash(data: spki)) == pinnedSPKI,
              WifiCertificateDER.hasServerAuth(certificate) else { return false }

        // Pinned leaf становится единственным trust anchor. SSL policy без hostname проверяет
        // notBefore/notAfter, serverAuth и цепочку, но не требует DNS имени при DHCP.
        let policy = SecPolicyCreateSSL(true, nil)
        guard SecTrustSetPolicies(trust, policy) == errSecSuccess,
              SecTrustSetAnchorCertificates(trust, [certificate] as CFArray) == errSecSuccess,
              SecTrustSetAnchorCertificatesOnly(trust, true) == errSecSuccess,
              SecTrustSetNetworkFetchAllowed(trust, false) == errSecSuccess,
              SecTrustSetVerifyDate(trust, now as CFDate) == errSecSuccess else { return false }
        return SecTrustEvaluateWithError(trust, nil)
    }
}

/// Минимальный strict-DER reader для Extensions. SecCertificateCopyValues на iOS недоступен,
/// поэтому EKU читается из certificate DER, полученного через Security.framework.
private enum WifiCertificateDER {
    private struct Element {
        var tag: UInt8
        var content: Range<Int>
        var end: Int
    }

    private static let extensionEKU = [UInt8](arrayLiteral: 0x55, 0x1d, 0x25)
    private static let serverAuth = [UInt8](arrayLiteral: 0x2b, 0x06, 0x01, 0x05, 0x05, 0x07, 0x03, 0x01)

    static func hasServerAuth(_ certificate: SecCertificate) -> Bool {
        let bytes = Array(SecCertificateCopyData(certificate) as Data)
        do {
            let certificateElement = try element(in: bytes, at: 0, limit: bytes.count)
            guard certificateElement.tag == 0x30, certificateElement.end == bytes.count else { return false }
            let tbs = try element(in: bytes, at: certificateElement.content.lowerBound,
                                  limit: certificateElement.content.upperBound)
            guard tbs.tag == 0x30 else { return false }
            var cursor = tbs.content.lowerBound
            var field = try element(in: bytes, at: cursor, limit: tbs.content.upperBound)
            if field.tag == 0xa0 { // [0] EXPLICIT Version
                cursor = field.end
                field = try element(in: bytes, at: cursor, limit: tbs.content.upperBound)
            }
            // serialNumber, signature, issuer, validity, subject, subjectPublicKeyInfo.
            for expectedTag in [UInt8(0x02), 0x30, 0x30, 0x30, 0x30, 0x30] {
                guard field.tag == expectedTag else { return false }
                cursor = field.end
                if cursor < tbs.content.upperBound {
                    field = try element(in: bytes, at: cursor, limit: tbs.content.upperBound)
                }
            }
            while cursor < tbs.content.upperBound {
                let optional = try element(in: bytes, at: cursor, limit: tbs.content.upperBound)
                if optional.tag == 0xa3, // [3] EXPLICIT Extensions
                   try extensionsContainServerAuth(in: bytes, explicit: optional) { return true }
                cursor = optional.end
            }
        } catch {
            return false
        }
        return false
    }

    private static func extensionsContainServerAuth(in bytes: [UInt8], explicit: Element) throws -> Bool {
        let sequence = try element(in: bytes, at: explicit.content.lowerBound, limit: explicit.content.upperBound)
        guard sequence.tag == 0x30, sequence.end == explicit.content.upperBound else { return false }
        var cursor = sequence.content.lowerBound
        while cursor < sequence.content.upperBound {
            let extensionElement = try element(in: bytes, at: cursor, limit: sequence.content.upperBound)
            guard extensionElement.tag == 0x30 else { return false }
            var fieldCursor = extensionElement.content.lowerBound
            let oid = try element(in: bytes, at: fieldCursor, limit: extensionElement.content.upperBound)
            guard oid.tag == 0x06 else { return false }
            fieldCursor = oid.end
            if fieldCursor < extensionElement.content.upperBound {
                var next = try element(in: bytes, at: fieldCursor, limit: extensionElement.content.upperBound)
                if next.tag == 0x01 { // optional critical BOOLEAN
                    fieldCursor = next.end
                    next = try element(in: bytes, at: fieldCursor, limit: extensionElement.content.upperBound)
                }
                guard next.tag == 0x04, next.end == extensionElement.content.upperBound else { return false }
                if Array(bytes[oid.content]) == extensionEKU,
                   try extendedKeyUsageContainsServerAuth(in: bytes, octets: next) { return true }
            }
            cursor = extensionElement.end
        }
        return false
    }

    private static func extendedKeyUsageContainsServerAuth(in bytes: [UInt8], octets: Element) throws -> Bool {
        let sequence = try element(in: bytes, at: octets.content.lowerBound, limit: octets.content.upperBound)
        guard sequence.tag == 0x30, sequence.end == octets.content.upperBound else { return false }
        var cursor = sequence.content.lowerBound
        while cursor < sequence.content.upperBound {
            let oid = try element(in: bytes, at: cursor, limit: sequence.content.upperBound)
            guard oid.tag == 0x06 else { return false }
            if Array(bytes[oid.content]) == serverAuth { return true }
            cursor = oid.end
        }
        return false
    }

    private static func element(in bytes: [UInt8], at offset: Int, limit: Int) throws -> Element {
        guard offset >= 0, offset + 2 <= limit, limit <= bytes.count else { throw CoreError.badData("DER") }
        let tag = bytes[offset]
        guard tag & 0x1f != 0x1f else { throw CoreError.badData("DER tag") } // high-tag form не нужен в X.509 Extensions
        let firstLength = bytes[offset + 1]
        var contentStart = offset + 2
        let length: Int
        if firstLength < 0x80 {
            length = Int(firstLength)
        } else {
            let count = Int(firstLength & 0x7f)
            guard (1...4).contains(count), count > 0, contentStart + count <= limit,
                  bytes[contentStart] != 0 else { throw CoreError.badData("DER length") }
            var value = 0
            for byte in bytes[contentStart..<(contentStart + count)] {
                value = (value << 8) | Int(byte)
            }
            guard value >= 128 else { throw CoreError.badData("DER non-minimal length") }
            contentStart += count
            length = value
        }
        let end = contentStart + length
        guard end >= contentStart, end <= limit else { throw CoreError.badData("DER bounds") }
        return Element(tag: tag, content: contentStart..<end, end: end)
    }
}

/// SecKeyCopyExternalRepresentation возвращает PKCS#1 для RSA и X9.63 для EC, а не SPKI.
/// Здесь Security.framework извлекает ключ, после чего DER encoder восстанавливает именно
/// SubjectPublicKeyInfo = AlgorithmIdentifier + BIT STRING; хеш всего сертификата не используется.
private enum WifiSPKI {
    private static let rsaAlgorithm = Data([
        0x30, 0x0d, 0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x01, 0x05, 0x00,
    ])
    private static let p256Algorithm = Data([
        0x30, 0x13, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01,
        0x06, 0x08, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x03, 0x01, 0x07,
    ])
    private static let p384Algorithm = Data([
        0x30, 0x10, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01,
        0x06, 0x05, 0x2b, 0x81, 0x04, 0x00, 0x22,
    ])
    private static let p521Algorithm = Data([
        0x30, 0x10, 0x06, 0x07, 0x2a, 0x86, 0x48, 0xce, 0x3d, 0x02, 0x01,
        0x06, 0x05, 0x2b, 0x81, 0x04, 0x00, 0x23,
    ])

    static func der(for certificate: SecCertificate) -> Data? {
        guard let publicKey = SecCertificateCopyKey(certificate),
              let attributes = SecKeyCopyAttributes(publicKey) as? [String: Any],
              let keyType = attributes[kSecAttrKeyType as String] as? String,
              let bits = (attributes[kSecAttrKeySizeInBits as String] as? NSNumber)?.intValue else { return nil }
        var exportError: Unmanaged<CFError>?
        guard let exported = SecKeyCopyExternalRepresentation(publicKey, &exportError) as Data? else { return nil }

        let algorithm: Data
        if keyType == kSecAttrKeyTypeRSA as String {
            guard exported.first == 0x30 else { return nil } // DER RSAPublicKey (PKCS#1)
            algorithm = rsaAlgorithm
        } else if keyType == kSecAttrKeyTypeECSECPrimeRandom as String
                    || keyType == kSecAttrKeyTypeEC as String {
            let expectedCount: Int
            switch bits {
            case 256: algorithm = p256Algorithm; expectedCount = 65
            case 384: algorithm = p384Algorithm; expectedCount = 97
            case 521: algorithm = p521Algorithm; expectedCount = 133
            default: return nil
            }
            guard exported.count == expectedCount, exported.first == 0x04 else { return nil }
        } else {
            return nil
        }
        let bitString = derElement(tag: 0x03, content: Data([0x00]) + exported)
        return derElement(tag: 0x30, content: algorithm + bitString)
    }

    private static func derElement(tag: UInt8, content: Data) -> Data {
        var result = Data([tag])
        let length = content.count
        if length < 128 {
            result.append(UInt8(length))
        } else {
            var bytes: [UInt8] = []
            var remaining = length
            while remaining > 0 {
                bytes.insert(UInt8(remaining & 0xff), at: 0)
                remaining >>= 8
            }
            result.append(0x80 | UInt8(bytes.count))
            result.append(contentsOf: bytes)
        }
        result.append(content)
        return result
    }
}
