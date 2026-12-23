import CourtCore
import SwiftUI

@main
@MainActor
struct CourtMobileApp: App {
    #if COURTMON_PERSONAL_MOBILE
    // Opt-in signed commercial target only. The existing personal target never
    // initializes this receiver; the commercial target never starts legacy sync.
    var body: some Scene {
        WindowGroup { PersonalMobileRoot() }
    }
    #else
    @StateObject private var store = Store.shared
    @StateObject private var monitor = PhoneMonitor.shared
    @Environment(\.scenePhase) private var phase

    init() {
        PhoneMonitor.registerBackground()
    }

    var body: some Scene {
        WindowGroup {
            RootView()
                .tint(CourtDesign.burgundy)
                .environmentObject(store)
                .environmentObject(monitor)
                .task { await store.reload(); await store.resendJournal() }
                .onChange(of: phase) { p in
                    if p == .active { Task { await store.reload() } }
                    if p == .background, monitor.enabled { PhoneMonitor.scheduleBackground() }
                }
        }
    }
    #endif
}

#if !COURTMON_PERSONAL_MOBILE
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
        VStack(alignment: .leading, spacing: 5) {
            if let e = store.error {
                CourtStatusLabel(icon: "exclamationmark.triangle", title: "Ошибка обмена: \(e)", emphasis: true)
            } else if store.loading {
                HStack(spacing: 8) {
                    ProgressView().controlSize(.small)
                    Text("Обновление данных").font(.footnote).foregroundStyle(CourtDesign.muted)
                }
            }
            if store.pendingCount > 0 {
                CourtStatusLabel(icon: "arrow.triangle.2.circlepath", title: "Правок ждут компьютера: \(store.pendingCount)")
            }
            if let snapshot = store.snapshot {
                CourtStatusLabel(icon: "clock", title: "Снимок на \(snapshot.generated)")
            } else if !store.loading {
                CourtStatusLabel(icon: "exclamationmark.circle", title: "Подтверждённого снимка пока нет", emphasis: true)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(10)
        .background(CourtDesign.raised)
        .overlay(alignment: .leading) {
            Rectangle().fill(store.error != nil ? CourtDesign.burgundy : CourtDesign.line).frame(width: 3)
        }
    }
}
#endif
