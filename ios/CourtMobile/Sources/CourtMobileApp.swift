import CourtCore
import SwiftUI

@main
struct CourtMobileApp: App {
    @StateObject private var store = Store()
    @Environment(\.scenePhase) private var phase

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(store)
                .task { await store.reload() }
                .onChange(of: phase) { p in
                    if p == .active { Task { await store.reload() } }
                }
        }
    }
}

struct RootView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        if store.configured {
            TabView {
                CasesView().tabItem { Label("Дела", systemImage: "folder") }
                HearingsView().tabItem { Label("Заседания", systemImage: "calendar") }
                DeadlinesView().tabItem { Label("Сроки", systemImage: "exclamationmark.circle") }
                JournalView().tabItem { Label("Журнал", systemImage: "list.bullet.rectangle") }
                SettingsView().tabItem { Label("Ещё", systemImage: "gearshape") }
            }
        } else {
            NavigationStack { SetupView() }
        }
    }
}

/// Сообщение об ошибке и отметка о неприменённых правках — вверху списков.
struct StatusBanner: View {
    @EnvironmentObject var store: Store

    var body: some View {
        if let e = store.error {
            Label(e, systemImage: "exclamationmark.triangle").font(.footnote).foregroundStyle(.red)
        } else if store.pendingCount > 0 {
            Label("Правок ждут компьютера: \(store.pendingCount)", systemImage: "arrow.triangle.2.circlepath")
                .font(.footnote).foregroundStyle(.secondary)
        } else if let s = store.snapshot {
            Text("Данные на \(s.generated)" + (s.node_name.map { " · \($0)" } ?? ""))
                .font(.footnote).foregroundStyle(.secondary)
        }
    }
}
