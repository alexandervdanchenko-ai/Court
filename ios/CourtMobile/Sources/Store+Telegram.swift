import CourtCore
import CryptoKit
import Foundation

/// Интеграция TDLib с приложением. Секреты живут в Keychain; телефон открывает чат с bot user_id из QR,
/// а не с владельцем и не с произвольным chat_id, введённым пользователем.
extension Store {
    static var telegramRootURL: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("telegram", isDirectory: true)
    }

    var hasSavedTelegramCredentials: Bool {
        Keychain.load("telegram.api_id") != nil && Keychain.load("telegram.api_hash") != nil
            && Keychain.load("telegram.database_key") != nil
    }

    func persistTelegramBinding(key: SyncKey, botUserID: Int64?) throws {
        guard let botUserID = botUserID else { return }
        let encoded = key.raw.base64EncodedString()
            .replacingOccurrences(of: "=", with: "")
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
        guard Keychain.save("telegram.key", encoded) else {
            throw CoreError.badData("не удалось сохранить Telegram-ключ в связке ключей")
        }
        // В UserDefaults только публичный bot user_id. Token, firm key и TDLib secrets сюда не попадают.
        defaults.set(String(botUserID), forKey: "telegram.bot_id")
        telegramKey = key
        telegramBotUserID = botUserID
    }

    func configureTelegram(apiIDText: String, apiHash: String) async {
        if telegramAuthenticator != nil {
            await restoreTelegram()
            return
        }
        await performTelegramOperation {
            guard self.telegramKey != nil, self.telegramBotUserID != nil else {
                throw CoreError.badData("сначала отсканируйте QR с Telegram-каналом")
            }
            let databaseKey: Data
            if let encoded = Keychain.load("telegram.database_key") {
                guard let saved = Data(base64Encoded: encoded), saved.count == 32 else {
                    throw CoreError.badData("ключ базы TDLib повреждён; отключите и подключите телефон заново")
                }
                databaseKey = saved
            } else {
                databaseKey = SymmetricKey(size: .bits256).withUnsafeBytes { Data($0) }
            }
            let configuration = try self.makeTelegramConfiguration(
                apiIDText: apiIDText, apiHash: apiHash, databaseKey: databaseKey)
            let normalizedID = apiIDText.trimmingCharacters(in: .whitespacesAndNewlines)
            let normalizedHash = apiHash.trimmingCharacters(in: .whitespacesAndNewlines)
            guard Keychain.save("telegram.api_id", normalizedID),
                  Keychain.save("telegram.api_hash", normalizedHash),
                  Keychain.save("telegram.database_key", databaseKey.base64EncodedString()) else {
                throw CoreError.badData("не удалось сохранить параметры TDLib в связке ключей")
            }
            try await self.bootstrapTelegram(configuration: configuration)
        }
        if configured { await reload() }
    }

    func restoreTelegram() async {
        guard telegramKey != nil, telegramBotUserID != nil, hasSavedTelegramCredentials else { return }
        await performTelegramOperation {
            let configuration = try self.savedTelegramConfiguration()
            try await self.bootstrapTelegram(configuration: configuration)
        }
        if configured { await reload() }
    }

    func submitTelegramPhone(_ phone: String) async {
        await performTelegramOperation {
            guard let authenticator = self.telegramAuthenticator else { throw CoreError.badData("TDLib не запущен") }
            let phase = try await authenticator.submitPhoneNumber(phone)
            self.telegramPhase = phase
            if phase == .ready { try await self.finishTelegramAuthorization() }
        }
        if configured { await reload() }
    }

    func submitTelegramCode(_ code: String) async {
        await performTelegramOperation {
            guard let authenticator = self.telegramAuthenticator else { throw CoreError.badData("TDLib не запущен") }
            let phase = try await authenticator.submitCode(code)
            self.telegramPhase = phase
            if phase == .ready { try await self.finishTelegramAuthorization() }
        }
        if configured { await reload() }
    }

    func submitTelegramPassword(_ password: String) async {
        await performTelegramOperation {
            guard let authenticator = self.telegramAuthenticator else { throw CoreError.badData("TDLib не запущен") }
            let phase = try await authenticator.submitPassword(password)
            self.telegramPhase = phase
            if phase == .ready { try await self.finishTelegramAuthorization() }
        }
        if configured { await reload() }
    }

    private func performTelegramOperation(_ operation: () async throws -> Void) async {
        guard !telegramBusy else { return }
        telegramBusy = true
        error = nil
        defer { telegramBusy = false }
        do {
            try await operation()
        } catch {
            // Server message, API hash, phone, code, password и ciphertext наружу не передаются.
            self.error = Self.safeTelegramError(error)
        }
    }

    private func savedTelegramConfiguration() throws -> TDLibClientConfiguration {
        guard let apiID = Keychain.load("telegram.api_id"),
              let apiHash = Keychain.load("telegram.api_hash"),
              let encodedKey = Keychain.load("telegram.database_key"),
              let databaseKey = Data(base64Encoded: encodedKey), databaseKey.count == 32 else {
            throw CoreError.badData("сохранённые параметры TDLib")
        }
        return try makeTelegramConfiguration(apiIDText: apiID, apiHash: apiHash, databaseKey: databaseKey)
    }

    private func makeTelegramConfiguration(apiIDText: String, apiHash: String,
                                           databaseKey: Data) throws -> TDLibClientConfiguration {
        let normalizedID = apiIDText.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalizedHash = apiHash.trimmingCharacters(in: .whitespacesAndNewlines)
        guard Int32(normalizedID) != nil else { throw CoreError.badData("Telegram API ID") }
        let root = Self.telegramRootURL
        return try TDLibClientConfiguration(
            apiID: Int32(normalizedID) ?? 0,
            apiHash: normalizedHash,
            databaseEncryptionKey: databaseKey,
            databaseDirectory: root.appendingPathComponent("db", isDirectory: true),
            filesDirectory: root.appendingPathComponent("files", isDirectory: true),
            applicationVersion: Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "1.0")
    }

    private func bootstrapTelegram(configuration: TDLibClientConfiguration) async throws {
        if let cleanup = telegramCleanupTask {
            await cleanup.value
            telegramCleanupTask = nil
        }
        if telegramAuthenticator == nil {
            let connection = try TDLibNativeConnection.bundled()
            let authenticator = try TDLibAuthenticator(connection: connection, configuration: configuration)
            telegramConnection = connection
            telegramAuthenticator = authenticator
        }
        guard let authenticator = telegramAuthenticator else { throw CoreError.badData("TDLib не запущен") }
        let phase = try await authenticator.start()
        telegramPhase = phase
        if phase == .ready { try await finishTelegramAuthorization() }
    }

    private func finishTelegramAuthorization() async throws {
        guard let connection = telegramConnection, let authenticator = telegramAuthenticator,
              let botUserID = telegramBotUserID, telegramKey != nil else {
            throw CoreError.badData("привязка Telegram-бота")
        }
        if telegramAdapter == nil || telegramSender == nil || telegramIncoming == nil {
            let chatID = try await authenticator.openPrivateChat(peerUserID: botUserID)
            let root = Self.telegramRootURL
            let incoming = try TelegramIncomingStore(
                directory: root.appendingPathComponent("incoming", isDirectory: true))
            let adapter = try TDLibAdapter(
                connection: connection,
                chatID: chatID,
                // Аргумент называется ownerUserID по историческому контракту; фактически это sender bot user_id.
                ownerUserID: botUserID,
                staging: incoming,
                outgoingDirectory: root.appendingPathComponent("outgoing", isDirectory: true))
            let state = TelegramSendState(file: root.appendingPathComponent("send-state.json"))
            let pacer = try TelegramPacer(historyFile: root.appendingPathComponent("pacing.json"))
            telegramIncoming = incoming
            telegramAdapter = adapter
            telegramSendState = state
            telegramSender = TelegramSender(transport: adapter, pacer: pacer, chatID: String(chatID))
        }
        telegramPhase = .ready
        applyKeyForSelection()
        updateTelegramReceiveActivity()
    }

    // MARK: единый receive-loop

    func updateTelegramReceiveActivity() {
        if telegramReady && (selection == .telegram || selection == .auto) {
            startTelegramReceiveLoop()
        } else {
            stopTelegramReceiveLoop()
        }
    }

    private func startTelegramReceiveLoop() {
        guard telegramReceiveTask == nil, let adapter = telegramAdapter, telegramReady else { return }
        telegramReceiveGeneration += 1
        let generation = telegramReceiveGeneration
        telegramReceiveTask = Task { [weak self, adapter] in
            while !Task.isCancelled {
                do {
                    let accepted = try await adapter.receiveOnce()
                    if accepted { self?.telegramIncomingDidChange() }
                } catch let transportError as TelegramTransportError {
                    if transportError.code == .cancelled || Task.isCancelled { break }
                    self?.telegramReceiveFailed(transportError)
                    break
                } catch {
                    if Task.isCancelled { break }
                    self?.telegramReceiveFailed(nil)
                    break
                }
            }
            if let self = self, self.telegramReceiveGeneration == generation {
                self.telegramReceiveTask = nil
            }
        }
    }

    private func stopTelegramReceiveLoop() {
        telegramReceiveGeneration += 1
        let task = telegramReceiveTask
        telegramReceiveTask = nil
        task?.cancel()
    }

    private func pauseTelegramReceiveLoop() async {
        telegramReceiveGeneration += 1
        let task = telegramReceiveTask
        telegramReceiveTask = nil
        task?.cancel()
        if let task = task { await task.value }
    }

    private func telegramIncomingDidChange() {
        if reloading {
            telegramReloadPending = true
        } else {
            Task { await self.reload() }
        }
    }

    private func telegramReceiveFailed(_ transportError: TelegramTransportError?) {
        if let transportError = transportError {
            appendError(Self.safeTelegramError(transportError))
        } else {
            appendError("Telegram: приём остановлен; обновите данные для повторного подключения.")
        }
    }

    /// На snapshot-only iPhone применяются только полные v2 snapshots. Журналы и команды ПК здесь не исполняются.
    nonisolated static func readTelegramSnapshots(staging: TelegramIncomingStore,
                                                   key: SyncKey) throws -> [MobileSnapshot] {
        var result: [MobileSnapshot] = []
        for transferID in try staging.pendingTransfers() {
            guard let manifest = try staging.manifest(for: transferID), manifest.kind == .snapshot,
                  try staging.payload(transferID: transferID) != nil else { continue }
            var decoded: MobileSnapshot?
            _ = try staging.consume(transferID: transferID) { payload in
                var candidate = try decodeMobileSnapshot(payload, key: key)
                guard candidate.snapshot.v == 2, candidate.snapshot.node != nil else {
                    throw CoreError.badData("Telegram snapshot v2")
                }
                candidate.relayStamp = try RelaySnapshotPolicy.stamp(
                    for: candidate.snapshot, envelopeNode: manifest.nodeID)
                candidate.channel = .telegram
                decoded = candidate
            }
            if let decoded = decoded { result.append(decoded) }
        }
        _ = try staging.cleanup()
        return result
    }

    // MARK: persistent outbox

    func sendAllTelegram() async throws {
        guard !licenseLocked else { throw TelegramTransportError(.licenseLocked, temporary: false) }
        guard telegramReady, let sender = telegramSender, let state = telegramSendState else {
            throw TelegramTransportError(.unauthorized, temporary: false)
        }
        if Date() < telegramRetryNotBefore {
            throw TelegramTransportError(.rateLimited,
                retryAfter: telegramRetryNotBefore.timeIntervalSinceNow, temporary: true)
        }
        // Нельзя оставить receiveOnce и sendDocument одновременно ожидающими разные updates одного потока.
        await pauseTelegramReceiveLoop()
        var attemptedTransfer = false
        defer {
            updateTelegramReceiveActivity()
            // sendDocument сам обрабатывает updates во время финального ACK, включая входящие документы ПК.
            if attemptedTransfer { telegramIncomingDidChange() }
        }
        while let packet = try outbox.packet() {
            guard !licenseLocked else { throw TelegramTransportError(.licenseLocked, temporary: false) }
            let prepared = try await state.prepare(packet: packet)
            attemptedTransfer = true
            let result = await sender.send(
                prepared.transfer,
                startAt: prepared.nextDocument,
                maxDocuments: prepared.transfer.documentCount,
                acknowledge: { nextDocument in
                    try await state.acknowledge(
                        packetID: packet.id,
                        nextDocument: nextDocument,
                        documentCount: prepared.transfer.documentCount)
                })
            if let failure = result.failure {
                if let retryAfter = failure.retryAfter, failure.temporary {
                    telegramRetryNotBefore = Date().addingTimeInterval(max(1, retryAfter))
                }
                throw TelegramTransportError(failure.code, retryAfter: failure.retryAfter,
                                             temporary: failure.temporary)
            }
            guard result.complete, result.nextDocument == prepared.transfer.documentCount else {
                throw TelegramTransportError(.invalidResponse, temporary: false)
            }
            // Telegram ACK никогда не меняет relay cursor/baseSeq.
            try outbox.acknowledge(packetID: packet.id, nextCursor: packet.baseSeq)
            try await state.finish(packetID: packet.id)
        }
        telegramRetryNotBefore = .distantPast
    }

    static func blocksTelegramFallback(_ error: TelegramTransportError) -> Bool {
        switch error.code {
        case .unauthorized, .accessDenied, .licenseLocked:
            return true
        default:
            return false
        }
    }

    static func safeTelegramError(_ error: Error) -> String {
        if let native = error as? TDLibNativeError {
            switch native {
            case .libraryUnavailable:
                return "Telegram: в сборку не встроен подписанный TDLib framework."
            case .missingSymbol:
                return "Telegram: встроенная версия TDLib не поддерживает текущий C API."
            case .invalidClient:
                return "Telegram: TDLib не создал клиент. Перезапустите приложение."
            }
        }
        if let transport = error as? TelegramTransportError {
            switch transport.code {
            case .unauthorized:
                return "Telegram: сессия не авторизована или отозвана. Повторите вход."
            case .accessDenied:
                return "Telegram: приватный чат с ботом недоступен. Отсканируйте актуальный QR."
            case .licenseLocked:
                return "Telegram: синхронизация приостановлена лицензией."
            case .rateLimited:
                return "Telegram: превышена частота отправки; повтор разрешён после указанной Telegram паузы."
            case .timeout, .networkError, .proxyError, .temporarilyUnavailable:
                return "Telegram: сеть временно недоступна; очередь и позиция отправки сохранены."
            case .payloadTooLarge, .invalidDocument, .invalidResponse:
                return "Telegram: документ или ответ отклонён; данные не применялись."
            case .persistenceError, .pacingError:
                return "Telegram: локальное состояние не сохранено; сетевая отправка остановлена."
            case .cancelled:
                return "Telegram: операция отменена."
            case .busy:
                return "Telegram: другая операция ещё выполняется."
            case .transportError:
                return "Telegram: операция не выполнена; очередь сохранена."
            }
        }
        if error is CancellationError { return "Telegram: операция отменена." }
        return "Telegram: проверьте параметры подключения и повторите операцию."
    }

    // MARK: отзыв и очистка

    func clearTelegramConfiguration() async {
        if let cleanup = telegramCleanupTask {
            await cleanup.value
            telegramCleanupTask = nil
        }
        await pauseTelegramReceiveLoop()
        let connection = telegramConnection
        detachTelegramRuntime()
        removeTelegramSecrets()
        await Self.closeAndEraseTelegram(connection: connection)
    }

    func clearTelegramOnReset() {
        telegramReceiveGeneration += 1
        let receive = telegramReceiveTask
        telegramReceiveTask = nil
        receive?.cancel()
        let connection = telegramConnection
        let previous = telegramCleanupTask
        detachTelegramRuntime()
        removeTelegramSecrets()
        // Новый bootstrap обязан дождаться этой задачи, поэтому старая база не удаляется под новым client.
        telegramCleanupTask = Task { [weak self] in
            if let previous = previous { await previous.value }
            if let receive = receive {
                receive.cancel()
                await receive.value
            }
            do {
                if let connection = connection { try await connection.close() }
                let root = Self.telegramRootURL
                if FileManager.default.fileExists(atPath: root.path) {
                    try FileManager.default.removeItem(at: root)
                }
            } catch {
                // При неподтверждённом Closed каталог не удаляем: живой native client не должен потерять базу на диске.
                self?.appendError("Telegram: сессия не закрылась штатно; защищённые локальные файлы сохранены.")
            }
        }
    }

    private func detachTelegramRuntime() {
        telegramConnection = nil
        telegramAuthenticator = nil
        telegramAdapter = nil
        telegramIncoming = nil
        telegramSendState = nil
        telegramSender = nil
        telegramKey = nil
        telegramBotUserID = nil
        telegramPhase = .initializing
        telegramRetryNotBefore = .distantPast
        telegramReloadPending = false
        relayTelegramFailures = 0
    }

    private func removeTelegramSecrets() {
        Keychain.delete("telegram.api_id")
        Keychain.delete("telegram.api_hash")
        Keychain.delete("telegram.database_key")
        Keychain.delete("telegram.key")
        defaults.removeObject(forKey: "telegram.bot_id")
    }

    private static func closeAndEraseTelegram(connection: TDLibNativeConnection?) async {
        do {
            if let connection = connection { try await connection.close() }
            let root = telegramRootURL
            if FileManager.default.fileExists(atPath: root.path) {
                try FileManager.default.removeItem(at: root)
            }
        } catch {
            // Не раскрываем причину native/OS error и не удаляем каталог без подтверждённого закрытия.
        }
    }
}
