#if COURTMON_PERSONAL_MOBILE
import CourtCore
import SwiftUI

/// Separate native commercial application. No legacy transport, direct court
/// monitoring, case edits, payment controls or commands to the desktop.
@MainActor
struct PersonalMobileRoot: View {
    @StateObject private var reader=PersonalMobileReader()
    @Environment(\.scenePhase) private var phase

    var body: some View {
        TabView {
            PersonalCaseList(reader:reader,hearingsOnly:false)
                .tabItem { Label("Дела",systemImage:"folder") }
            PersonalCaseList(reader:reader,hearingsOnly:true)
                .tabItem { Label("Заседания",systemImage:"calendar") }
            PersonalAccountView(reader:reader)
                .tabItem { Label("Аккаунт",systemImage:"person.crop.circle") }
        }
        .tint(CourtDesign.burgundy)
        .privacySensitive()
        // Cover the whole tab hierarchy in the app switcher/inactive scene,
        // including a search field containing a case number.
        .overlay {
            if phase != .active {
                ZStack {
                    CourtDesign.graphite.ignoresSafeArea()
                    Label("CourtMonitor · сведения скрыты",systemImage:"lock.shield")
                        .foregroundStyle(.white).font(.headline)
                }
                .accessibilityLabel("Личные сведения скрыты")
            }
        }
        .task { if phase == .active { reader.activate() } }
        .onChange(of:phase) { value in
            if value == .active { reader.activate() } else { reader.deactivate() }
        }
    }
}

@MainActor
struct PersonalCaseList: View {
    @ObservedObject var reader:PersonalMobileReader
    let hearingsOnly:Bool
    @State private var query=""
    @Environment(\.scenePhase) private var phase

    private var entries:[PersonalReaderCase] {
        let start=CourtDesign.moscowCalendar.startOfDay(for:Date())
        let needle=query.trimmingCharacters(in:.whitespacesAndNewlines).lowercased()
        return (reader.snapshot?.cases ?? []).filter { c in
            (!hearingsOnly || (DateParse.any(c.next_hearing) ?? .distantPast)>=start) &&
            (needle.isEmpty || [c.number,c.court_name,c.instance].contains { $0.lowercased().contains(needle) })
        }.sorted { lhs,rhs in
            (DateParse.any(lhs.next_hearing) ?? .distantFuture,lhs.number) <
                (DateParse.any(rhs.next_hearing) ?? .distantFuture,rhs.number)
        }
    }

    var body:some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment:.leading,spacing:0) {
                    CourtBrandHeader(title:hearingsOnly ? "Заседания" : "Реестр дел",
                                     subtitle:"Личный просмотр · данные с компьютера")
                    PersonalReaderStatus(reader:reader).padding(12)
                    if reader.checked,let snapshot=reader.snapshot {
                        CourtSectionHeading(title:hearingsOnly ? "Назначения в снимке" : "Дела в снимке",detail:String(entries.count))
                        if entries.isEmpty {
                            CourtEmptyState(icon:"folder",title:"Нет записей в выборке",
                                            message:"Отсутствие записи в снимке не подтверждает отсутствие событий на сайте суда.")
                        }
                        ForEach(Array(entries.enumerated()),id:\.offset) { _,c in
                            VStack(alignment:.leading,spacing:5) {
                                Text("№ "+(c.number.isEmpty ? "не указан" : c.number)).font(.headline).foregroundStyle(CourtDesign.text)
                                Text(c.court_name.isEmpty ? "Суд не указан" : c.court_name)
                                    .font(.subheadline).foregroundStyle(CourtDesign.muted)
                                if !c.instance.isEmpty { Text(c.instance).font(.caption).foregroundStyle(CourtDesign.muted) }
                                if let d=DateParse.any(c.next_hearing) {
                                    let known=DateParse.hasKnownTime(c.next_hearing)
                                    CourtStatusLabel(icon:"calendar",title:DateParse.ru(d,time:known)+(known ? "" : " · время не указано"),emphasis:true)
                                }
                            }.padding(.horizontal,16).padding(.vertical,12)
                                .frame(maxWidth:.infinity,alignment:.leading).background(CourtDesign.surface)
                                .accessibilityElement(children:.combine)
                            Divider().overlay(CourtDesign.line).padding(.leading,16)
                        }
                        Text("Снимок на "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(snapshot.generated))))
                            .font(.caption).foregroundStyle(CourtDesign.muted).padding(12)
                    } else if reader.loading {
                        CourtEmptyState(icon:"clock",title:"Проверяем доступ",
                                        message:"Сведения появятся после проверки подписки и снимка.")
                    } else if reader.checked {
                        CourtEmptyState(icon:"tray",title:"Снимка пока нет",
                                        message:"Доступ подтверждён. Сформируйте снимок на ПК и обновите сведения.")
                    } else {
                        CourtEmptyState(icon:"lock.shield",title:"Сведения не показаны",
                                        message:reader.paired ? "Обновите доступ. При отказе проверьте подключение на ПК." :
                                            "Подключите телефон в разделе «Аккаунт».")
                    }
                }
            }.background(CourtDesign.canvas)
                .navigationTitle(hearingsOnly ? "Заседания" : "Дела")
                .searchable(text:$query,prompt:"Номер дела или суд")
                .onChange(of:phase) { value in if value != .active { query="" } }
                .onChange(of:reader.paired) { value in if !value { query="" } }
                .refreshable { await reader.refreshAndWait() }
                .toolbar { Button { reader.refresh() } label: { Label("Обновить",systemImage:"arrow.clockwise") } }
        }
    }
}

@MainActor
struct PersonalReaderStatus:View {
    @ObservedObject var reader:PersonalMobileReader
    var body:some View {
        VStack(alignment:.leading,spacing:6) {
            if reader.loading {
                HStack { ProgressView(); Text("Проверяем доступ и снимок").font(.footnote) }
            }
            if let message=reader.message {
                CourtStatusLabel(icon:"exclamationmark.triangle",title:message,emphasis:true)
            }
            if reader.checked,let a=reader.access {
                CourtStatusLabel(icon:"checkmark.shield",title:"Доступ подтверждён: "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.checked_at))))
                if let s=reader.snapshot {
                    CourtStatusLabel(icon:"clock",title:"Снимок на "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(s.generated))))
                    if s.isStale(checkedAt:a.checked_at) {
                        CourtStatusLabel(icon:"exclamationmark.triangle",title:"Снимок старше 45 минут. Проверьте обновление на ПК.",emphasis:true)
                    }
                } else {
                    CourtStatusLabel(icon:"clock",title:"Подтверждённого снимка пока нет",emphasis:true)
                }
                Text("Снимок не является подтверждением непрерывной работы мониторинга.")
                    .font(.caption).foregroundStyle(CourtDesign.muted)
            } else if !reader.loading {
                CourtStatusLabel(icon:"lock",title:"Нет подтверждённого доступа",emphasis:true)
            }
        }.frame(maxWidth:.infinity,alignment:.leading).padding(12).background(CourtDesign.raised)
    }
}

@MainActor
struct PersonalAccountView:View {
    @ObservedObject var reader:PersonalMobileReader
    @State private var code=""
    @State private var scanning=false
    @State private var disconnecting=false
    @Environment(\.scenePhase) private var phase

    var body:some View {
        NavigationStack {
            ScrollView {
                VStack(alignment:.leading,spacing:0) {
                    CourtBrandHeader(title:"Личный аккаунт",subtitle:"Подключение и состояние подписки")
                    PersonalReaderStatus(reader:reader).padding(12)
                    CourtSectionHeading(title:"Подписка и доступ")
                    VStack(alignment:.leading,spacing:8) {
                        if reader.checked,let a=reader.access {
                            Text("Подписка подтверждена").font(.headline).foregroundStyle(CourtDesign.text)
                            Text("Действует до "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.subscription_until))))
                                .foregroundStyle(CourtDesign.muted)
                            Text("Разрешение телефона до "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.access_until))))
                                .foregroundStyle(CourtDesign.muted)
                        } else {
                            Text("Статус подписки не подтверждён").font(.headline).foregroundStyle(CourtDesign.text)
                            Text("Обновите сведения после подключения.").foregroundStyle(CourtDesign.muted)
                        }
                    }.frame(maxWidth:.infinity,alignment:.leading).padding(16).background(CourtDesign.surface)
                    CourtSectionHeading(title:"Подключение телефона")
                    VStack(alignment:.leading,spacing:12) {
                        if !reader.configured {
                            Text("Эта сборка пока не содержит подтверждённого адреса сервера.")
                                .foregroundStyle(CourtDesign.muted)
                        } else {
                            Text(reader.paired ? "Для другого аккаунта сначала отключите текущее подключение. Код обновления текущего аккаунта можно применить здесь." :
                                 "Код подключения формируется в личном кабинете ПК. Это разрешение только на просмотр.")
                                .font(.subheadline).foregroundStyle(CourtDesign.muted)
                            SecureField("Код подключения",text:$code)
                                .textInputAutocapitalization(.never).autocorrectionDisabled().privacySensitive()
                                .textFieldStyle(.roundedBorder)
                            Button {
                                let entered=code
                                code=""
                                reader.pair(entered)
                            } label: { Label("Применить код",systemImage:"link") }
                                .buttonStyle(.borderedProminent).disabled(code.isEmpty || reader.loading)
                            Button { scanning=true } label: { Label("Сканировать QR подключения",systemImage:"qrcode.viewfinder") }
                                .disabled(reader.loading)
                            if reader.paired {
                                Button("Отключить телефон",role:.destructive) { disconnecting=true }
                            }
                            Button { reader.refresh() } label: { Label("Обновить статус",systemImage:"arrow.clockwise") }
                        }
                    }.frame(maxWidth:.infinity,alignment:.leading).padding(16).background(CourtDesign.surface)
                }
            }
            .background(CourtDesign.canvas)
            .navigationTitle("Аккаунт")
            .onChange(of:phase) { value in
                if value != .active { code=""; scanning=false; disconnecting=false }
            }
            .sheet(isPresented:$scanning) {
                QRScannerView { value in scanning=false; code=""; reader.pair(value) }
                    .ignoresSafeArea()
            }
            .confirmationDialog("Отключить этот телефон?",isPresented:$disconnecting,titleVisibility:.visible) {
                Button("Отключить",role:.destructive) { code=""; reader.disconnect() }
                Button("Отмена",role:.cancel) {}
            } message: { Text("Локальное подключение удаляется с телефона. Отзыв серверного доступа выполняется на ПК.") }
        }
    }
}
#endif
