import CourtCore
import SwiftUI

@main
struct CourtMobileApp: App {
    @StateObject private var store = Store.shared
    @StateObject private var monitor = PhoneMonitor.shared
    @Environment(\.scenePhase) private var phase

    init() {
        PhoneMonitor.registerBackground()
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .environmentObject(store)
                .environmentObject(monitor)
                .task { await store.reload(); await store.resendJournal() }
                .onChange(of: phase) { p in
                    if p == .active { Task { await store.reload() } }
                    if p == .background, monitor.enabled { PhoneMonitor.scheduleBackground() }
                }
        }
    }
}

struct RootView: View {
    @EnvironmentObject var store: Store

    var body: some View {
        if store.configured {
            if store.hardLocked, let info = store.licenseInfo {
                LockView(info: info)
            } else {
                TabView {
                    CasesView().tabItem { Label("Дела", systemImage: "folder") }
                    HearingsView().tabItem { Label("Заседания", systemImage: "calendar") }
                    DeadlinesView().tabItem { Label("Сроки", systemImage: "exclamationmark.circle") }
                    JournalView().tabItem { Label("Журнал", systemImage: "list.bullet.rectangle") }
                    SettingsView().tabItem { Label("Ещё", systemImage: "gearshape") }
                }
                .safeAreaInset(edge: .top) {
                    if store.softLocked, let info = store.licenseInfo {
                        LicenseBanner(info: info)
                    }
                }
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
