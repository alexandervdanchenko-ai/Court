import Foundation
import XCTest
@testable import CourtCore

private actor NativeAuthMockConnection: TDLibJSONConnection {
    private var state: String
    private var updates: [Data] = []
    private(set) var requests: [[String: Any]] = []
    var failNextRequest = false

    init(initialState: String = "authorizationStateWaitTdlibParameters") {
        state = initialState
    }

    private func data(_ object: [String: Any]) throws -> Data {
        try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
    }

    private func transition(_ next: String) throws {
        state = next
        // Посторонний update не должен сбрасывать auth state machine в unsupported.
        updates.append(try data([
            "@type": "updateConnectionState", "state": ["@type": "connectionStateConnecting"],
        ]))
        updates.append(try data([
            "@type": "updateAuthorizationState",
            "authorization_state": ["@type": next],
        ]))
    }

    func request(_ request: Data) async throws -> Data {
        let object = try JSONSerialization.jsonObject(with: request) as? [String: Any] ?? [:]
        requests.append(object)
        let extra = object["@extra"] as? String ?? ""
        let type = object["@type"] as? String ?? ""
        if failNextRequest {
            failNextRequest = false
            return try data(["@type": "error", "code": 401,
                             "message": "private password ciphertext", "@extra": extra])
        }
        var response: [String: Any]
        switch type {
        case "getAuthorizationState":
            response = ["@type": state]
        case "setTdlibParameters":
            XCTAssertEqual(object["use_test_dc"] as? Bool, false)
            XCTAssertEqual(object["use_message_database"] as? Bool, false)
            XCTAssertEqual(object["use_secret_chats"] as? Bool, false)
            response = ["@type": "ok"]
            try transition("authorizationStateWaitPhoneNumber")
        case "setAuthenticationPhoneNumber":
            response = ["@type": "ok"]
            try transition("authorizationStateWaitCode")
        case "checkAuthenticationCode":
            response = ["@type": "ok"]
            try transition("authorizationStateWaitPassword")
        case "checkAuthenticationPassword":
            response = ["@type": "ok"]
            try transition("authorizationStateReady")
        case "createPrivateChat":
            response = ["@type": "chat", "id": 900,
                        "type": ["@type": "chatTypePrivate",
                                 "user_id": tdlibInteger(object["user_id"]) ?? 0]]
        default:
            response = ["@type": "error", "code": 400, "message": "unexpected test request"]
        }
        response["@extra"] = extra
        return try data(response)
    }

    func nextUpdate() async throws -> Data {
        guard !updates.isEmpty else { throw CancellationError() }
        return updates.removeFirst()
    }
}

private final class NativeAPIMock: @unchecked Sendable {
    private let lock = NSLock()
    private var events: [Data] = []
    private(set) var sent: [String] = []
    let unloaded = XCTestExpectation(description: "TDLib unloaded after authorizationStateClosed")

    func api() -> TDLibNativeAPI {
        TDLibNativeAPI(create: { 7 }, send: { clientID, request in
            self.send(clientID: clientID, request: request)
        }, receive: { _ in
            self.lock.lock()
            let result = self.events.isEmpty ? nil : self.events.removeFirst()
            self.lock.unlock()
            if result == nil { Thread.sleep(forTimeInterval: 0.005) }
            return result
        }, unload: { self.unloaded.fulfill() })
    }

    private func send(clientID: Int32, request: String) {
        lock.lock()
        sent.append(request)
        lock.unlock()
        guard let data = request.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let extra = object["@extra"] as? String else { return }
        do {
            let type = object["@type"] as? String
            if type == "getAuthorizationState" {
                try enqueue(["@type": "updateConnectionState", "state": ["@type": "connectionStateReady"]])
                try enqueue(["@type": "authorizationStateReady", "@extra": extra])
            } else if type == "close" {
                try enqueue(["@type": "ok", "@extra": extra])
                try enqueue(["@type": "updateAuthorizationState",
                             "authorization_state": ["@type": "authorizationStateClosed"]])
            }
        } catch {}
    }

    private func enqueue(_ object: [String: Any]) throws {
        let data = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])
        lock.lock()
        events.append(data)
        lock.unlock()
    }
}

final class TelegramNativeTests: XCTestCase {
    private func configuration(root: URL) throws -> TDLibClientConfiguration {
        try TDLibClientConfiguration(
            apiID: 12345, apiHash: String(repeating: "a", count: 32),
            databaseEncryptionKey: Data((0..<32).map(UInt8.init)),
            databaseDirectory: root.appendingPathComponent("db"),
            filesDirectory: root.appendingPathComponent("files"),
            applicationVersion: "1.0")
    }

    private func root(_ name: String) -> URL {
        FileManager.default.temporaryDirectory
            .appendingPathComponent("telegram-native-\(name)-\(UUID().uuidString)", isDirectory: true)
    }

    func testAuthorizationPhoneCodePasswordAndBoundBotChat() async throws {
        let connection = NativeAuthMockConnection()
        let authenticator = try TDLibAuthenticator(connection: connection, configuration: configuration(root: root("flow")))
        let initial = try await authenticator.start()
        XCTAssertEqual(initial, .waitPhoneNumber)
        let phonePhase = try await authenticator.submitPhoneNumber("+79001234567")
        XCTAssertEqual(phonePhase, .waitCode)
        let codePhase = try await authenticator.submitCode("12345")
        XCTAssertEqual(codePhase, .waitPassword)
        let passwordPhase = try await authenticator.submitPassword("not-persisted-password")
        XCTAssertEqual(passwordPhase, .ready)
        let chatID = try await authenticator.openPrivateChat(peerUserID: 123456789)
        XCTAssertEqual(chatID, 900)

        let requests = await connection.requests
        let types = requests.map { $0["@type"] as? String ?? "" }
        XCTAssertEqual(types, ["getAuthorizationState", "setTdlibParameters",
                               "setAuthenticationPhoneNumber", "checkAuthenticationCode",
                               "checkAuthenticationPassword", "createPrivateChat"])
        let parameters = try XCTUnwrap(requests.first { $0["@type"] as? String == "setTdlibParameters" })
        XCTAssertEqual(parameters["api_id"] as? Int32, 12345)
        XCTAssertEqual(parameters["database_encryption_key"] as? String,
                       Data((0..<32).map(UInt8.init)).base64EncodedString())
        let phone = try XCTUnwrap(requests.first { $0["@type"] as? String == "setAuthenticationPhoneNumber" })
        XCTAssertTrue(phone["settings"] is NSNull)
        let chat = try XCTUnwrap(requests.last)
        XCTAssertEqual(chat["force"] as? Bool, false)
    }

    func testRestoredReadySessionDoesNotAskForPhoneAgain() async throws {
        let connection = NativeAuthMockConnection(initialState: "authorizationStateReady")
        let authenticator = try TDLibAuthenticator(connection: connection, configuration: configuration(root: root("ready")))
        let phase = try await authenticator.start()
        XCTAssertEqual(phase, .ready)
        let requests = await connection.requests
        XCTAssertEqual(requests.map { $0["@type"] as? String ?? "" }, ["getAuthorizationState"])
    }

    func testUnsupportedRegistrationStopsWithoutInventingCredentials() async throws {
        let connection = NativeAuthMockConnection(initialState: "authorizationStateWaitRegistration")
        let authenticator = try TDLibAuthenticator(connection: connection, configuration: configuration(root: root("unsupported")))
        let phase = try await authenticator.start()
        XCTAssertEqual(phase, .unsupported)
        let requests = await connection.requests
        XCTAssertEqual(requests.count, 1)
    }

    func testAuthorizationErrorDoesNotLeakServerMessageOrPassword() async throws {
        let connection = NativeAuthMockConnection(initialState: "authorizationStateWaitPassword")
        let authenticator = try TDLibAuthenticator(connection: connection, configuration: configuration(root: root("error")))
        _ = try await authenticator.start()
        await connection.setFailure()
        do {
            _ = try await authenticator.submitPassword("private-password")
            XCTFail("401 должен быть отклонён")
        } catch let error as TelegramTransportError {
            XCTAssertEqual(error.code, .unauthorized)
            let diagnostic = String(describing: error)
            XCTAssertFalse(diagnostic.contains("private password ciphertext"))
            XCTAssertFalse(diagnostic.contains("private-password"))
        }
    }

    func testTelegramOnlyPairContainsPublicBotIDButNeverToken() throws {
        let key = Data((0..<32).map(UInt8.init)).base64EncodedString()
            .replacingOccurrences(of: "=", with: "")
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
        let pair = try PairInfo("courtmon://pair?v=2&k=\(key)&tg=123456789")
        XCTAssertEqual(pair.telegramBotUserID, 123456789)
        XCTAssertNil(pair.relay)
        XCTAssertNil(pair.wifi)
        XCTAssertThrowsError(try PairInfo("courtmon://pair?v=2&k=\(key)&tg=123456789&tg=987"))
        XCTAssertThrowsError(try PairInfo("courtmon://pair?v=2&k=\(key)&tg=%2B123"))
        XCTAssertThrowsError(try PairInfo("courtmon://pair?v=2&k=\(key)&tg=123456789:secret"))
    }

    func testNativeConnectionSeparatesResponseAndUpdateAndClosesSafely() async throws {
        let mock = NativeAPIMock()
        let connection = try TDLibNativeConnection(api: mock.api())
        let request = try JSONSerialization.data(withJSONObject: [
            "@type": "getAuthorizationState", "@extra": "request-1",
        ])
        let response = try await connection.request(request)
        let object = try JSONSerialization.jsonObject(with: response) as? [String: Any]
        XCTAssertEqual(object?["@type"] as? String, "authorizationStateReady")
        let update = try await connection.nextUpdate()
        let updateObject = try JSONSerialization.jsonObject(with: update) as? [String: Any]
        XCTAssertEqual(updateObject?["@type"] as? String, "updateConnectionState")
        try await connection.close()
        await fulfillment(of: [mock.unloaded], timeout: 2)
    }
}

private extension NativeAuthMockConnection {
    func setFailure() { failNextRequest = true }
}
