import Foundation
#if canImport(Darwin)
import Darwin
#endif

/// Текущий C API TDLib: td_create_client_id/td_send/td_receive. Старый td_json_client_* не используется.
/// closures позволяют XCTest подменить C ABI, не поставляя нативную библиотеку в SwiftPM target.
struct TDLibNativeAPI: @unchecked Sendable {
    let create: @Sendable () -> Int32
    let send: @Sendable (Int32, String) -> Void
    let receive: @Sendable (Double) -> Data?
    let unload: @Sendable () -> Void
}

public enum TDLibNativeError: Error, Sendable {
    case libraryUnavailable
    case missingSymbol
    case invalidClient
}

#if canImport(Darwin)
/// Sendable-обёртка не делает pointer потокобезопасным сама по себе: unload вызывает только receive-loop после Closed.
private struct TDLibLibraryHandle: @unchecked Sendable {
    let raw: UnsafeMutableRawPointer

    func unload() { dlclose(raw) }
}
#endif

/// Единственный receive-loop и реестр @extra. Ответы запросов не смешиваются с update-очередью адаптера.
public final class TDLibNativeConnection: TDLibJSONConnection, @unchecked Sendable {
    private static let receiveGate = NSLock()
    private static let maximumEventBytes = 2 * 1024 * 1024

    private let api: TDLibNativeAPI
    private let clientID: Int32
    private let lock = NSLock()
    private var pending: [String: CheckedContinuation<Data, Error>] = [:]
    private var updates: [Data] = []
    private var updateWaiters: [UUID: CheckedContinuation<Data, Error>] = [:]
    private var waiterOrder: [UUID] = []
    private var terminationWaiters: [UUID: CheckedContinuation<Void, Error>] = [:]
    private var closed = false
    private var terminated = false

    init(api: TDLibNativeAPI) throws {
        let identifier = api.create()
        guard identifier > 0 else {
            api.unload()
            throw TDLibNativeError.invalidClient
        }
        self.api = api
        clientID = identifier
        DispatchQueue(label: "ru.danchenko.courtmonitor.tdlib.receive").async { [self] in
            receiveLoop()
        }
    }

    /// Загружает только подписанный framework, заранее встроенный в приложение. Библиотека не скачивается runtime.
    public static func load(frameworkURL: URL) throws -> TDLibNativeConnection {
#if canImport(Darwin)
        guard frameworkURL.isFileURL, !frameworkURL.path.isEmpty else { throw TDLibNativeError.libraryUnavailable }
        guard let handle = frameworkURL.path.withCString({ dlopen($0, RTLD_NOW | RTLD_LOCAL) }) else {
            throw TDLibNativeError.libraryUnavailable
        }
        func symbol<T>(_ name: String, as: T.Type) throws -> T {
            guard let address = dlsym(handle, name) else {
                dlclose(handle)
                throw TDLibNativeError.missingSymbol
            }
            return unsafeBitCast(address, to: T.self)
        }
        do {
            typealias Create = @convention(c) () -> Int32
            typealias Send = @convention(c) (Int32, UnsafePointer<CChar>?) -> Void
            typealias Receive = @convention(c) (Double) -> UnsafePointer<CChar>?
            let create = try symbol("td_create_client_id", as: Create.self)
            let send = try symbol("td_send", as: Send.self)
            let receive = try symbol("td_receive", as: Receive.self)
            let library = TDLibLibraryHandle(raw: handle)
            let api = TDLibNativeAPI(
                create: { create() },
                send: { clientID, request in request.withCString { send(clientID, $0) } },
                receive: { timeout in
                    guard let pointer = receive(timeout) else { return nil }
                    return Data(bytes: pointer, count: strlen(pointer))
                },
                unload: { library.unload() })
            return try TDLibNativeConnection(api: api)
        } catch {
            // symbol() уже закрыл handle при отсутствии символа; повторный dlclose здесь не нужен.
            throw error
        }
#else
        throw TDLibNativeError.libraryUnavailable
#endif
    }

    public static func bundled() throws -> TDLibNativeConnection {
        let roots = [
            Bundle.main.privateFrameworksURL,
            Bundle.main.bundleURL.appendingPathComponent("Frameworks", isDirectory: true),
            Bundle.main.bundleURL,
        ].compactMap { $0 }
        let names = ["TDLib.framework/TDLib", "tdjson.framework/tdjson"]
        for root in roots {
            for name in names {
                let candidate = root.appendingPathComponent(name)
                if FileManager.default.fileExists(atPath: candidate.path) {
                    return try load(frameworkURL: candidate)
                }
            }
        }
        throw TDLibNativeError.libraryUnavailable
    }

    public func request(_ request: Data) async throws -> Data {
        guard !request.isEmpty, request.count <= 64 * 1024,
              let object = try? JSONSerialization.jsonObject(with: request) as? [String: Any],
              let extra = object["@extra"] as? String, !extra.isEmpty,
              let text = String(data: request, encoding: .utf8) else {
            throw TelegramTransportError(.invalidResponse, temporary: false)
        }
        return try await withCheckedThrowingContinuation { continuation in
            lock.lock()
            if closed {
                lock.unlock()
                continuation.resume(throwing: TelegramTransportError(.invalidResponse, temporary: false))
                return
            }
            guard pending[extra] == nil else {
                lock.unlock()
                continuation.resume(throwing: TelegramTransportError(.invalidResponse, temporary: false))
                return
            }
            pending[extra] = continuation
            lock.unlock()
            api.send(clientID, text)
            DispatchQueue.global().asyncAfter(deadline: .now() + 30) { [weak self] in
                self?.timeoutRequest(extra)
            }
        }
    }

    public func nextUpdate() async throws -> Data {
        let identifier = UUID()
        return try await withTaskCancellationHandler(operation: {
            try await withCheckedThrowingContinuation { continuation in
                var immediate: Result<Data, Error>?
                lock.lock()
                if Task.isCancelled {
                    immediate = .failure(CancellationError())
                } else if !updates.isEmpty {
                    immediate = .success(updates.removeFirst())
                } else if closed {
                    immediate = .failure(TelegramTransportError(.cancelled, temporary: false))
                } else {
                    updateWaiters[identifier] = continuation
                    waiterOrder.append(identifier)
                }
                lock.unlock()
                if let immediate = immediate {
                    continuation.resume(with: immediate)
                }
            }
        }, onCancel: {
            cancelUpdate(identifier)
        })
    }

    /// current TDLib API закрывает client через запрос close и автоматически освобождает его после state Closed.
    /// Возврат означает именно authorizationStateClosed: вызывающий код может безопасно удалить каталоги сессии.
    public func close() async throws {
        let state = terminationState()
        if state.terminated { return }
        if state.unavailable { throw TelegramTransportError(.invalidResponse, temporary: false) }
        let data = try JSONSerialization.data(withJSONObject: [
            "@type": "close", "@extra": UUID().uuidString.lowercased(),
        ], options: [.sortedKeys])
        _ = try await request(data)
        try await waitForTermination()
    }

    private func terminationState() -> (terminated: Bool, unavailable: Bool) {
        lock.lock()
        defer { lock.unlock() }
        return (terminated, closed && !terminated)
    }

    private func waitForTermination() async throws {
        let identifier = UUID()
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            lock.lock()
            if terminated {
                lock.unlock()
                continuation.resume()
            } else if closed {
                lock.unlock()
                continuation.resume(throwing: TelegramTransportError(.invalidResponse, temporary: false))
            } else {
                terminationWaiters[identifier] = continuation
                lock.unlock()
            }
        }
    }

    private func timeoutRequest(_ extra: String) {
        let continuation: CheckedContinuation<Data, Error>?
        lock.lock()
        continuation = pending.removeValue(forKey: extra)
        lock.unlock()
        continuation?.resume(throwing: TelegramTransportError(.timeout, temporary: true))
    }

    private func cancelUpdate(_ identifier: UUID) {
        let continuation: CheckedContinuation<Data, Error>?
        lock.lock()
        continuation = updateWaiters.removeValue(forKey: identifier)
        lock.unlock()
        continuation?.resume(throwing: CancellationError())
    }

    private func nextWaiterLocked() -> CheckedContinuation<Data, Error>? {
        while !waiterOrder.isEmpty {
            let identifier = waiterOrder.removeFirst()
            if let waiter = updateWaiters.removeValue(forKey: identifier) { return waiter }
        }
        return nil
    }

    private func receiveLoop() {
        var safeToUnload = false
        while true {
            lock.lock()
            let shouldStop = closed
            lock.unlock()
            if shouldStop { break }
            Self.receiveGate.lock()
            let data = api.receive(1)
            Self.receiveGate.unlock()
            guard let data = data else { continue }
            if data.isEmpty || data.count > Self.maximumEventBytes {
                failAll(TelegramTransportError(.invalidResponse, temporary: false))
                break
            }
            if route(data) {
                safeToUnload = true
                break
            }
        }
        // После повреждённого event нельзя выгрузить код ещё живого client. Выгрузка только после state Closed.
        if safeToUnload { api.unload() }
    }

    /// true означает подтверждённый authorizationStateClosed, после которого TDLib освободила client.
    private func route(_ data: Data) -> Bool {
        let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any]
        let extra = object?["@extra"] as? String
        var response: CheckedContinuation<Data, Error>?
        var update: CheckedContinuation<Data, Error>?
        lock.lock()
        if let extra = extra {
            // Поздний ответ после timeout игнорируется, а не становится ложным update.
            response = pending.removeValue(forKey: extra)
        } else if !closed {
            if let waiter = nextWaiterLocked() {
                update = waiter
            } else {
                updates.append(data)
            }
        }
        lock.unlock()
        response?.resume(returning: data)
        update?.resume(returning: data)

        if object?["@type"] as? String == "updateAuthorizationState",
           let state = object?["authorization_state"] as? [String: Any],
           state["@type"] as? String == "authorizationStateClosed" {
            let terminations: [CheckedContinuation<Void, Error>]
            lock.lock()
            terminated = true
            terminations = Array(terminationWaiters.values)
            terminationWaiters.removeAll()
            lock.unlock()
            failAll(TelegramTransportError(.cancelled, temporary: false), terminating: true)
            terminations.forEach { $0.resume() }
            return true
        }
        return false
    }

    private func failAll(_ error: Error, terminating: Bool = false) {
        let responses: [CheckedContinuation<Data, Error>]
        let waiters: [CheckedContinuation<Data, Error>]
        let terminations: [CheckedContinuation<Void, Error>]
        lock.lock()
        closed = true
        responses = Array(pending.values)
        waiters = Array(updateWaiters.values)
        terminations = terminating ? [] : Array(terminationWaiters.values)
        pending.removeAll()
        updateWaiters.removeAll()
        waiterOrder.removeAll()
        updates.removeAll()
        if !terminating { terminationWaiters.removeAll() }
        lock.unlock()
        responses.forEach { $0.resume(throwing: error) }
        waiters.forEach { $0.resume(throwing: error) }
        terminations.forEach { $0.resume(throwing: error) }
    }
}

public struct TDLibClientConfiguration: Sendable {
    public let apiID: Int32
    public let apiHash: String
    public let databaseEncryptionKey: Data
    public let databaseDirectory: URL
    public let filesDirectory: URL
    public let systemLanguageCode: String
    public let deviceModel: String
    public let systemVersion: String
    public let applicationVersion: String

    public init(apiID: Int32, apiHash: String, databaseEncryptionKey: Data,
                databaseDirectory: URL, filesDirectory: URL,
                systemLanguageCode: String = "ru", deviceModel: String = "iPhone",
                systemVersion: String = "", applicationVersion: String) throws {
        let hashBytes = Array(apiHash.utf8)
        guard apiID > 0, (32...128).contains(hashBytes.count),
              hashBytes.allSatisfy({ $0 > 32 && $0 < 127 }),
              databaseEncryptionKey.count == 32,
              databaseDirectory.isFileURL, filesDirectory.isFileURL,
              !databaseDirectory.path.isEmpty, !filesDirectory.path.isEmpty,
              !systemLanguageCode.isEmpty, !deviceModel.isEmpty, !applicationVersion.isEmpty else {
            throw CoreError.badData("параметры TDLib")
        }
        self.apiID = apiID
        self.apiHash = apiHash
        self.databaseEncryptionKey = databaseEncryptionKey
        self.databaseDirectory = databaseDirectory
        self.filesDirectory = filesDirectory
        self.systemLanguageCode = systemLanguageCode
        self.deviceModel = deviceModel
        self.systemVersion = systemVersion
        self.applicationVersion = applicationVersion
    }
}

public enum TDLibAuthorizationPhase: String, Equatable, Sendable {
    case initializing
    case waitPhoneNumber
    case waitCode
    case waitPassword
    case ready
    case closed
    case unsupported
}

/// Конечный автомат авторизации. Коды/пароль живут только в вызове и никогда не попадают в state или ошибки.
public actor TDLibAuthenticator {
    private let connection: any TDLibJSONConnection
    private let configuration: TDLibClientConfiguration
    public private(set) var phase: TDLibAuthorizationPhase = .initializing

    public init(connection: any TDLibJSONConnection,
                configuration: TDLibClientConfiguration) throws {
        self.connection = connection
        self.configuration = configuration
        try FileManager.default.createDirectory(
            at: configuration.databaseDirectory, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(
            at: configuration.filesDirectory, withIntermediateDirectories: true)
        try telegramProtect(configuration.databaseDirectory)
        try telegramProtect(configuration.filesDirectory)
    }

    @discardableResult
    public func start() async throws -> TDLibAuthorizationPhase {
        let current = try await request("getAuthorizationState", fields: [:])
        try await process(current)
        return try await waitForRequiredStep()
    }

    @discardableResult
    public func submitPhoneNumber(_ phoneNumber: String) async throws -> TDLibAuthorizationPhase {
        guard phase == .waitPhoneNumber else { throw CoreError.badData("состояние авторизации TDLib") }
        let bytes = Array(phoneNumber.utf8)
        guard bytes.first == 43, (9...16).contains(bytes.count),
              bytes.dropFirst().allSatisfy({ (48...57).contains($0) }),
              bytes.dropFirst().first != 48 else { throw CoreError.badData("номер телефона Telegram") }
        _ = try await request("setAuthenticationPhoneNumber", fields: [
            "phone_number": phoneNumber, "settings": NSNull(),
        ])
        phase = .initializing
        return try await waitForRequiredStep()
    }

    @discardableResult
    public func submitCode(_ code: String) async throws -> TDLibAuthorizationPhase {
        guard phase == .waitCode else { throw CoreError.badData("состояние авторизации TDLib") }
        let bytes = Array(code.utf8)
        guard (3...16).contains(bytes.count), bytes.allSatisfy({ (48...57).contains($0) }) else {
            throw CoreError.badData("код авторизации Telegram")
        }
        _ = try await request("checkAuthenticationCode", fields: ["code": code])
        phase = .initializing
        return try await waitForRequiredStep()
    }

    @discardableResult
    public func submitPassword(_ password: String) async throws -> TDLibAuthorizationPhase {
        guard phase == .waitPassword, !password.isEmpty, password.utf8.count <= 256 else {
            throw CoreError.badData("состояние или пароль авторизации TDLib")
        }
        _ = try await request("checkAuthenticationPassword", fields: ["password": password])
        phase = .initializing
        return try await waitForRequiredStep()
    }

    /// После Ready открывает чат именно с ботом ПК. ownerUserID владельца здесь не используется как sender bot.
    public func openPrivateChat(peerUserID: Int64) async throws -> Int64 {
        guard phase == .ready, peerUserID > 0 else { throw CoreError.badData("приватный чат TDLib") }
        let response = try await request("createPrivateChat", fields: [
            "user_id": peerUserID, "force": false,
        ])
        guard response["@type"] as? String == "chat", let id = tdlibInteger(response["id"]), id > 0,
              let type = response["type"] as? [String: Any],
              type["@type"] as? String == "chatTypePrivate",
              tdlibInteger(type["user_id"]) == peerUserID else {
            throw TelegramTransportError(.accessDenied, temporary: false)
        }
        return id
    }

    private func waitForRequiredStep() async throws -> TDLibAuthorizationPhase {
        while phase == .initializing {
            let update = try await connection.nextUpdate()
            let object = try tdlibObject(update)
            try await process(object)
        }
        return phase
    }

    private func process(_ object: [String: Any]) async throws {
        let state: [String: Any]
        let objectType = object["@type"] as? String ?? ""
        if objectType == "updateAuthorizationState" {
            guard let nested = object["authorization_state"] as? [String: Any] else {
                throw TelegramTransportError(.invalidResponse, temporary: false)
            }
            state = nested
        } else if objectType.hasPrefix("authorizationState") {
            state = object
        } else {
            // updateConnectionState/updateOption и другие события не являются шагами авторизации.
            return
        }
        switch state["@type"] as? String {
        case "authorizationStateWaitTdlibParameters":
            _ = try await request("setTdlibParameters", fields: parameters())
            phase = .initializing
        case "authorizationStateWaitPhoneNumber":
            phase = .waitPhoneNumber
        case "authorizationStateWaitCode":
            phase = .waitCode
        case "authorizationStateWaitPassword":
            phase = .waitPassword
        case "authorizationStateReady":
            phase = .ready
        case "authorizationStateClosed", "authorizationStateLoggingOut":
            phase = .closed
        case "authorizationStateClosing":
            phase = .initializing
        default:
            // QR other-device, registration, email и неизвестные будущие состояния не угадываются.
            phase = .unsupported
        }
    }

    private func parameters() -> [String: Any] {
        [
            "use_test_dc": false,
            "database_directory": configuration.databaseDirectory.path,
            "files_directory": configuration.filesDirectory.path,
            "database_encryption_key": configuration.databaseEncryptionKey.base64EncodedString(),
            "use_file_database": true,
            "use_chat_info_database": true,
            "use_message_database": false,
            "use_secret_chats": false,
            "api_id": configuration.apiID,
            "api_hash": configuration.apiHash,
            "system_language_code": configuration.systemLanguageCode,
            "device_model": configuration.deviceModel,
            "system_version": configuration.systemVersion,
            "application_version": configuration.applicationVersion,
        ]
    }

    private func request(_ type: String, fields: [String: Any]) async throws -> [String: Any] {
        var object = fields
        object["@type"] = type
        let extra = UUID().uuidString.lowercased()
        object["@extra"] = extra
        let requestData = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        guard requestData.count <= 64 * 1024 else {
            throw TelegramTransportError(.invalidResponse, temporary: false)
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
}
