import Foundation

/// Разбор только сгенерированных CourtMonitor-имён, без использования внешнего имени как пути.
public enum TelegramDocumentName {
    public struct Parsed: Equatable, Sendable {
        public let transferID: String
        public let part: Int             // 0 — manifest, 1...8 — часть ciphertext

        public init(transferID: String, part: Int) {
            self.transferID = transferID
            self.part = part
        }
    }

    public static func parse(_ name: String) throws -> Parsed {
        guard name.hasPrefix("courtmon-"), name.utf8.count == name.count, name.utf8.count <= 80 else {
            throw CoreError.badData("имя Telegram-документа")
        }
        let transferID: String
        let part: Int
        if name.hasSuffix(".json") {
            transferID = String(name.dropFirst(9).dropLast(5))
            part = 0
        } else {
            guard name.hasSuffix(".bin") else { throw CoreError.badData("имя Telegram-документа") }
            let stem = name.dropLast(4)
            guard let separator = stem.lastIndex(of: "-") else {
                throw CoreError.badData("имя Telegram-документа")
            }
            transferID = String(stem[..<separator].dropFirst(9))
            let number = stem[stem.index(after: separator)...]
            guard number.count == 4, number.utf8.allSatisfy({ (48...57).contains($0) }),
                  let parsed = Int(number), parsed >= 1, parsed <= TelegramLimits.maxParts else {
                throw CoreError.badData("номер части Telegram")
            }
            part = parsed
        }
        guard TelegramMobileValidation.uuid(transferID) else {
            throw CoreError.badData("Telegram transfer_id")
        }
        return Parsed(transferID: transferID, part: part)
    }
}

func tdlibInteger(_ value: Any?) -> Int64? {
    guard let number = value as? NSNumber, String(cString: number.objCType) != "c" else { return nil }
    let result = number.int64Value
    guard number.doubleValue.isFinite, number.doubleValue == Double(result) else { return nil }
    return result
}

func tdlibObject(_ data: Data, maxBytes: Int = 1024 * 1024) throws -> [String: Any] {
    guard !data.isEmpty, data.count <= maxBytes else { throw CoreError.badData("размер TDLib JSON") }
    do {
        guard let object = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            throw CoreError.badData("TDLib JSON")
        }
        return object
    } catch {
        throw CoreError.badData("формат TDLib JSON")
    }
}

public struct TDLibIncomingDocument: Equatable, Sendable {
    public let chatID: Int64
    public let senderUserID: Int64
    public let fileID: Int
    public let name: String
    public let expectedSize: Int

    public init(chatID: Int64, senderUserID: Int64, fileID: Int, name: String, expectedSize: Int) {
        self.chatID = chatID
        self.senderUserID = senderUserID
        self.fileID = fileID
        self.name = name
        self.expectedSize = expectedSize
    }
}

enum TDLibDelivery {
    case success
    case failure(TelegramTransportError)
}

enum TDLibErrorMapper {
    private static func retryAfter(_ message: String) -> TimeInterval? {
        let pattern = #"(?i)(?:retry after |FLOOD_WAIT_)([0-9]{1,6})"#
        guard let regex = try? NSRegularExpression(pattern: pattern) else { return nil }
        let range = NSRange(message.startIndex..., in: message)
        guard let match = regex.firstMatch(in: message, range: range),
              let valueRange = Range(match.range(at: 1), in: message),
              let seconds = Double(message[valueRange]) else { return nil }
        return seconds
    }

    static func error(code: Int, message: String) -> TelegramTransportError {
        // TDLib запрещает показывать/обрабатывать message при коде 406; наружу сообщение не передаётся никогда.
        if code == 406 { return TelegramTransportError(.invalidResponse, temporary: false) }
        switch code {
        case 400, 404:
            return TelegramTransportError(.invalidDocument, temporary: false)
        case 401:
            return TelegramTransportError(.unauthorized, temporary: false)
        case 403:
            return TelegramTransportError(.accessDenied, temporary: false)
        case 408:
            return TelegramTransportError(.timeout, temporary: true)
        case 413:
            return TelegramTransportError(.payloadTooLarge, temporary: false)
        case 429:
            return TelegramTransportError(.rateLimited, retryAfter: retryAfter(message), temporary: true)
        case 500...599:
            return TelegramTransportError(.temporarilyUnavailable, temporary: true)
        default:
            return TelegramTransportError(.transportError, temporary: false)
        }
    }
}

public enum TDLibUpdateCodec {
    public static func incomingDocument(_ data: Data, chatID: Int64,
                                        ownerUserID: Int64) throws -> TDLibIncomingDocument? {
        let update = try tdlibObject(data)
        guard update["@type"] as? String == "updateNewMessage" else { return nil }
        guard let message = update["message"] as? [String: Any],
              let actualChat = tdlibInteger(message["chat_id"]) else {
            throw CoreError.badData("TDLib updateNewMessage")
        }
        // Чужие чаты, группы и собственное echo не попадают даже в staging.
        guard actualChat == chatID, message["is_outgoing"] as? Bool != true,
              let sender = message["sender_id"] as? [String: Any],
              sender["@type"] as? String == "messageSenderUser",
              tdlibInteger(sender["user_id"]) == ownerUserID else { return nil }
        guard let content = message["content"] as? [String: Any],
              content["@type"] as? String == "messageDocument",
              let document = content["document"] as? [String: Any],
              let name = document["file_name"] as? String else { return nil }
        guard name.hasPrefix("courtmon-") else { return nil }
        let parsed = try TelegramDocumentName.parse(name)
        guard let file = document["document"] as? [String: Any],
              let rawID = tdlibInteger(file["id"]), rawID > 0, rawID <= Int64(Int32.max),
              let size = tdlibInteger(file["size"]), let expected = tdlibInteger(file["expected_size"]),
              size >= 0, expected >= 0 else {
            throw CoreError.badData("TDLib document")
        }
        let maxBytes = parsed.part == 0 ? TelegramLimits.maxManifestBytes : TelegramLimits.partSize
        guard max(size, expected) <= Int64(maxBytes) else { throw CoreError.badData("размер TDLib document") }
        return TDLibIncomingDocument(chatID: actualChat, senderUserID: ownerUserID,
                                     fileID: Int(rawID), name: name, expectedSize: Int(max(size, expected)))
    }

    static func sentMessageID(_ response: [String: Any]) throws -> Int64 {
        guard response["@type"] as? String == "message",
              let id = tdlibInteger(response["id"]), id > 0 else {
            throw TelegramTransportError(.invalidResponse, temporary: false)
        }
        return id
    }

    static func delivery(_ data: Data, oldMessageID: Int64,
                         chatID: Int64) throws -> TDLibDelivery? {
        let update = try tdlibObject(data)
        guard let type = update["@type"] as? String,
              type == "updateMessageSendSucceeded" || type == "updateMessageSendFailed" else { return nil }
        guard let oldID = tdlibInteger(update["old_message_id"]) else {
            throw TelegramTransportError(.invalidResponse, temporary: false)
        }
        guard oldID == oldMessageID else { return nil }
        guard let message = update["message"] as? [String: Any],
              tdlibInteger(message["chat_id"]) == chatID else {
            throw TelegramTransportError(.invalidResponse, temporary: false)
        }
        if type == "updateMessageSendSucceeded" { return .success }
        guard let error = update["error"] as? [String: Any],
              let code = tdlibInteger(error["code"]) else {
            throw TelegramTransportError(.invalidResponse, temporary: false)
        }
        let errorMessage = error["message"] as? String ?? ""
        return .failure(TDLibErrorMapper.error(code: Int(code), message: errorMessage))
    }
}

/// TDLibNativeConnection владеет текущим td_create_client_id и единым update stream.
/// Авторизация, api_id/api_hash и database_encryption_key остаются в native bootstrap; ключ базы TDLib
/// должен храниться в Keychain. CourtCore не получает firm key, activation key или pair token.
public protocol TDLibJSONConnection: Sendable {
    /// Отправляет запрос и возвращает ответ с тем же @extra. Async updates идут только через nextUpdate().
    func request(_ request: Data) async throws -> Data
    func nextUpdate() async throws -> Data
}

/// Реальный протокольный адаптер TDLib JSON API. Нативная библиотека подключается через TDLibJSONConnection.
public actor TDLibAdapter: TelegramTransport {
    private let connection: any TDLibJSONConnection
    private let chatID: Int64
    // Историческое имя аргумента сохранено для ABI исходников; здесь ожидается user_id бота-отправителя ПК.
    private let ownerUserID: Int64
    private let staging: TelegramIncomingStore
    private let outgoingDirectory: URL
    private var chatValidated = false
    private var sending = false

    public init(connection: any TDLibJSONConnection, chatID: Int64, ownerUserID: Int64,
                staging: TelegramIncomingStore, outgoingDirectory: URL) throws {
        guard chatID > 0, ownerUserID > 0 else { throw CoreError.badData("приватный чат TDLib") }
        self.connection = connection
        self.chatID = chatID
        self.ownerUserID = ownerUserID
        self.staging = staging
        self.outgoingDirectory = outgoingDirectory
        try FileManager.default.createDirectory(at: outgoingDirectory, withIntermediateDirectories: true)
        try telegramProtect(outgoingDirectory)
    }

    private func requirePrivateChat() async throws {
        if chatValidated { return }
        let chat = try await request("getChat", fields: ["chat_id": chatID])
        guard chat["@type"] as? String == "chat", tdlibInteger(chat["id"]) == chatID,
              let type = chat["type"] as? [String: Any],
              type["@type"] as? String == "chatTypePrivate",
              tdlibInteger(type["user_id"]) == ownerUserID else {
            throw TelegramTransportError(.accessDenied, temporary: false)
        }
        chatValidated = true
    }

    private func request(_ type: String, fields: [String: Any]) async throws -> [String: Any] {
        var object = fields
        object["@type"] = type
        let extra = UUID().uuidString.lowercased()
        object["@extra"] = extra
        let requestData = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        guard requestData.count <= 64 * 1024 else {
            throw TelegramTransportError(.invalidDocument, temporary: false)
        }
        let responseData: Data
        do {
            responseData = try await connection.request(requestData)
        } catch let error as TelegramTransportError {
            throw error
        } catch {
            throw TelegramTransportError(.networkError, temporary: true)
        }
        let response = try tdlibObject(responseData)
        guard response["@extra"] as? String == extra else {
            throw TelegramTransportError(.invalidResponse, temporary: false)
        }
        if response["@type"] as? String == "error" {
            guard let code = tdlibInteger(response["code"]) else {
                throw TelegramTransportError(.invalidResponse, temporary: false)
            }
            let message = response["message"] as? String ?? ""
            throw TDLibErrorMapper.error(code: Int(code), message: message)
        }
        return response
    }

    private func nextUpdate() async throws -> Data {
        do {
            let data = try await connection.nextUpdate()
            _ = try tdlibObject(data)
            return data
        } catch let error as TelegramTransportError {
            throw error
        } catch is CancellationError {
            throw TelegramTransportError(.cancelled, temporary: false)
        } catch {
            throw TelegramTransportError(.networkError, temporary: true)
        }
    }

    /// Возврат означает updateMessageSendSucceeded, а не только первичный ответ sendMessage.
    public func sendDocument(chatID: String, name: String, data: Data) async throws {
        guard !sending else { throw TelegramTransportError(.busy, retryAfter: 1, temporary: true) }
        sending = true
        defer { sending = false }
        guard chatID == String(self.chatID) else {
            throw TelegramTransportError(.accessDenied, temporary: false)
        }
        let parsed = try TelegramDocumentName.parse(name)
        let maxBytes = parsed.part == 0 ? TelegramLimits.maxManifestBytes : TelegramLimits.partSize
        guard !data.isEmpty, data.count <= maxBytes else {
            throw TelegramTransportError(.invalidDocument, temporary: false)
        }
        if parsed.part == 0 {
            _ = try TelegramManifest.decode(data, expectedTransferID: parsed.transferID)
        }
        try await requirePrivateChat()
        let file = outgoingDirectory.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: file.path) {
            guard try telegramReadLimited(file, maxBytes: maxBytes) == data else {
                throw TelegramTransportError(.invalidDocument, temporary: false)
            }
        } else {
            try telegramAtomicWrite(data, to: file)
        }
        let response = try await request("sendMessage", fields: [
            "chat_id": self.chatID,
            "options": [
                "@type": "messageSendOptions",
                "disable_notification": true,
                "from_background": true,
                "protect_content": true,
                "allow_paid_broadcast": false,
                "paid_message_star_count": 0,
                "update_order_of_installed_sticker_sets": false,
                "sending_id": 0,
                "only_preview": false,
            ],
            "input_message_content": [
                "@type": "inputMessageDocument",
                "document": [
                    "@type": "inputDocument",
                    "document": ["@type": "inputFileLocal", "path": file.path],
                    "disable_content_type_detection": true,
                ],
                "caption": ["@type": "formattedText", "text": "", "entities": []],
            ],
        ])
        let messageID = try TDLibUpdateCodec.sentMessageID(response)
        while true {
            let update = try await nextUpdate()
            if let delivery = try TDLibUpdateCodec.delivery(update, oldMessageID: messageID, chatID: self.chatID) {
                switch delivery {
                case .success:
                    return
                case .failure(let error):
                    throw error
                }
            }
            _ = try await processIncoming(update)
        }
    }

    /// Единый receive-цикл приложения вызывает этот метод в idle. Во время sendUpdate обрабатывает сам sendDocument.
    @discardableResult
    public func receiveOnce() async throws -> Bool {
        guard !sending else { throw TelegramTransportError(.busy, retryAfter: 1, temporary: true) }
        try await requirePrivateChat()
        return try await processIncoming(try await nextUpdate())
    }

    private func processIncoming(_ update: Data) async throws -> Bool {
        guard let document = try TDLibUpdateCodec.incomingDocument(
            update, chatID: chatID, ownerUserID: ownerUserID) else { return false }
        let parsed = try TelegramDocumentName.parse(document.name)
        let maxBytes = parsed.part == 0 ? TelegramLimits.maxManifestBytes : TelegramLimits.partSize
        guard document.expectedSize <= maxBytes else { throw CoreError.badData("размер TDLib document") }
        let file = try await request("downloadFile", fields: [
            "file_id": document.fileID,
            "priority": 32,
            "offset": 0,
            "limit": 0,
            "synchronous": true,
        ])
        guard file["@type"] as? String == "file", tdlibInteger(file["id"]) == Int64(document.fileID),
              let local = file["local"] as? [String: Any],
              local["is_downloading_completed"] as? Bool == true,
              let path = local["path"] as? String, !path.isEmpty else {
            throw TelegramTransportError(.invalidResponse, temporary: false)
        }
        if let size = tdlibInteger(file["size"]), size > Int64(maxBytes) {
            throw CoreError.badData("размер скачанного TDLib document")
        }
        let data = try telegramReadLimited(URL(fileURLWithPath: path), maxBytes: maxBytes)
        if parsed.part == 0 {
            _ = try staging.addManifest(transferID: parsed.transferID, data: data)
        } else {
            _ = try staging.addPart(transferID: parsed.transferID, index: parsed.part, data: data)
        }
        return true
    }
}
