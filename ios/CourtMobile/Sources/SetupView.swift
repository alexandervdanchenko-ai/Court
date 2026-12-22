import CourtCore
import SwiftUI

struct SetupView: View {
    @EnvironmentObject var store: Store
    @State private var picking = false
    @State private var scanning = false
    @State private var code = ""
    @State private var message: String?
    @State private var applying = false

    var body: some View {
        Form {
            Section {
                Text("Приложение работает с теми же делами, что и программа «Мониторинг судебных дел» на компьютере, — через общую папку синхронизации в OneDrive. Вход в ГАС «Правосудие» и на портал mos-gorsud.ru остаётся на компьютере.")
                    .font(.callout)
            }
            Section("1. Общая папка (OneDrive)") {
                Text("Нужно приложение OneDrive на iPhone. Выберите папку «\(Store.syncDirName)» (или папку, внутри которой она лежит). Если на компьютере включён Wi-Fi или канал через интернет, этот шаг можно пропустить.")
                    .font(.footnote).foregroundStyle(.secondary)
                Button(store.folderURL == nil ? "Выбрать папку в «Файлах»" : "Папка: \(store.folderURL!.lastPathComponent)") {
                    picking = true
                }
            }
            Section("2. Код подключения") {
                Text("На компьютере: Настройки → Совместная работа → «Подключить iPhone».")
                    .font(.footnote).foregroundStyle(.secondary)
                Button("Сканировать QR-код") { scanning = true }
                TextField("или вставьте код courtmon://pair?k=…", text: $code)
                    .textInputAutocapitalization(.never).autocorrectionDisabled()
                Button {
                    apply(code)
                } label: {
                    if applying { ProgressView() } else { Text("Применить код") }
                }
                .disabled(code.isEmpty || applying)
                if store.key != nil { Label("Код принят", systemImage: "checkmark.seal").foregroundStyle(.green) }
                if let pcNode = store.wifiPCNode {
                    Label("Wi-Fi компьютер: \(pcNode)", systemImage: "wifi")
                        .foregroundStyle(.green)
                }
            }
            TelegramSetupSection()
            if let m = message { Section { Text(m).foregroundStyle(.red) } }
            if let e = store.error { Section { Text(e).foregroundStyle(.red) } }
        }
        .navigationTitle("Подключение")
        .sheet(isPresented: $picking) {
            FolderPicker { url in store.setFolder(url) }
        }
        .sheet(isPresented: $scanning) {
            QRScannerView { text in
                scanning = false
                apply(text)
            }
            .ignoresSafeArea()
        }
    }

    private func apply(_ text: String) {
        guard !applying else { return }
        applying = true
        message = nil
        Task {
            do {
                try await store.setPairCode(text)
                message = nil
            } catch {
                message = error.localizedDescription
            }
            applying = false
        }
    }
}
