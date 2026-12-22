import CourtCore
import SwiftUI

/// Один и тот же авторизационный flow доступен при первичном подключении и позже в настройках.
/// Все @State живут только на экране; Store не сохраняет phone/code/password.
struct TelegramSetupSection: View {
    @EnvironmentObject var store: Store
    @State private var apiID = ""
    @State private var apiHash = ""
    @State private var phone = ""
    @State private var code = ""
    @State private var password = ""

    var body: some View {
        Section("Telegram (резервный канал)") {
            if let bot = store.telegramBotUserID {
                LabeledContent("Публичный ID бота", value: String(bot))
                if store.telegramReady {
                    Label("Telegram авторизован, чат с ботом привязан", systemImage: "checkmark.seal")
                        .foregroundStyle(.green)
                } else {
                    authorizationContent
                }
                Text("Чат создаётся автоматически по ID бота из QR. Вводить chat_id не нужно. API hash и ключ базы TDLib хранятся в связке ключей; код и пароль не сохраняются.")
                    .font(.footnote).foregroundStyle(.secondary)
            } else {
                Text("Если Telegram включён на компьютере, отсканируйте новый QR подключения. Затем здесь появится авторизация пользовательской сессии TDLib.")
                    .font(.footnote).foregroundStyle(.secondary)
            }
            if store.telegramBusy { ProgressView() }
        }
    }

    @ViewBuilder
    private var authorizationContent: some View {
        if !store.hasSavedTelegramCredentials {
            TextField("Telegram API ID", text: $apiID)
                .keyboardType(.numberPad)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            SecureField("Telegram API hash", text: $apiHash)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            Button("Сохранить параметры и продолжить") {
                let enteredID = apiID
                let enteredHash = apiHash
                Task {
                    await store.configureTelegram(apiIDText: enteredID, apiHash: enteredHash)
                    apiHash = ""
                }
            }
            .disabled(apiID.isEmpty || apiHash.isEmpty || store.telegramBusy)
        }

        switch store.telegramPhase {
        case .initializing:
            if store.hasSavedTelegramCredentials {
                Button("Запустить TDLib / продолжить") {
                    Task { await store.restoreTelegram() }
                }.disabled(store.telegramBusy)
            }
        case .waitPhoneNumber:
            TextField("Телефон, например +79001234567", text: $phone)
                .keyboardType(.phonePad)
                .textContentType(.telephoneNumber)
            Button("Получить код") {
                let entered = phone
                Task {
                    await store.submitTelegramPhone(entered)
                    phone = ""
                }
            }.disabled(phone.isEmpty || store.telegramBusy)
        case .waitCode:
            TextField("Код из Telegram", text: $code)
                .keyboardType(.numberPad)
                .textContentType(.oneTimeCode)
            Button("Подтвердить код") {
                let entered = code
                Task {
                    await store.submitTelegramCode(entered)
                    code = ""
                }
            }.disabled(code.isEmpty || store.telegramBusy)
        case .waitPassword:
            SecureField("Пароль двухэтапной аутентификации", text: $password)
            Button("Подтвердить пароль") {
                let entered = password
                Task {
                    await store.submitTelegramPassword(entered)
                    password = ""
                }
            }.disabled(password.isEmpty || store.telegramBusy)
        case .ready:
            EmptyView()
        case .closed:
            Button("Повторить вход") {
                Task { await store.restoreTelegram() }
            }.disabled(store.telegramBusy)
        case .unsupported:
            Text("Это состояние авторизации не поддерживается. Сначала завершите регистрацию в обычном Telegram, затем повторите вход.")
                .font(.footnote).foregroundStyle(.secondary)
            Button("Проверить состояние снова") {
                Task { await store.restoreTelegram() }
            }.disabled(store.telegramBusy)
        }
    }
}
