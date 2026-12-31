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

// Presentation-only adapter: no credential, transport or authorization changes.
@MainActor
private extension PersonalMobileReader {
    func presentationState(foreground:Bool,transitionPending:Bool=false) -> PersonalPresentationState {
        let times=access.map {
            PersonalPresentationState.AccessTimes(checkedAt:$0.checked_at,
                                                  subscriptionUntil:$0.subscription_until,
                                                  accessUntil:$0.access_until)
        }
        return PersonalPresentationState.reduce(
            foreground:foreground,configured:configured,transitionPending:transitionPending,
            loading:loading,paired:paired,checked:checked,hasWarning:message != nil,
            access:times,hasSnapshot:snapshot != nil,now:Int64(Date().timeIntervalSince1970))
    }
}

// UI-only spoken summary. Include the date even in calendar rows whose
// visual date is provided by a section heading. Never infer a court timezone.
enum PersonalCaseSpokenSummary {
    static func text(_ record:PersonalReaderCase,reference:Date) -> String {
        func trimmed(_ value:String) -> String {
            value.trimmingCharacters(in:.whitespacesAndNewlines)
        }
        let number=trimmed(record.number)
        let court=trimmed(record.court_name)
        let instance=trimmed(record.instance)
        let rawHearing=trimmed(record.next_hearing)
        var parts=[
            number.isEmpty ? "Номер дела не указан" : "Номер дела: "+number,
            court.isEmpty ? "Суд не указан" : "Суд: "+court
        ]
        if !instance.isEmpty { parts.append("Инстанция: "+instance) }
        if rawHearing.isEmpty {
            parts.append("Дата следующего заседания в снимке не указана")
        } else if let hearing=PersonalHearingDate.parse(rawHearing) {
            let prefix=PersonalAgenda.dayRelation(hearing.date,relativeTo:reference) == .past ?
                "Прошедшая дата в снимке: " : "Дата заседания в снимке: "
            parts.append(prefix+PersonalAgenda.dateText(hearing.date))
            if hearing.hasKnownTime {
                parts.append("Время: "+PersonalAgenda.timeText(hearing.date)+", время из снимка, часовой пояс не указан")
            } else {
                parts.append("Время не указано")
            }
        } else {
            parts.append("Дата заседания в снимке не распознана")
        }
        return parts.joined(separator:". ")
    }
}

@MainActor
struct PersonalCaseList: View {
    @ObservedObject var reader:PersonalMobileReader
    let hearingsOnly:Bool
    @State private var query=""
    @State private var period:PersonalAgendaPeriod = .upcoming
    @Environment(\.scenePhase) private var phase
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var hasSearchQuery:Bool {
        !query.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty
    }

    private var matching:[PersonalReaderCase] {
        let needle=query.trimmingCharacters(in:.whitespacesAndNewlines).lowercased()
        return (reader.snapshot?.cases ?? []).filter { c in
            needle.isEmpty || [c.number,c.court_name,c.instance].contains { $0.lowercased().contains(needle) }
        }
    }

    private func periodTitle(_ value:PersonalAgendaPeriod) -> String {
        switch value {
        case .today: return "Сегодня (МСК)"
        case .nextSevenDays: return "7 календарных дней (МСК)"
        case .upcoming: return "Сегодня и далее (МСК)"
        }
    }

    private func dayTitle(_ date:Date,reference:Date) -> String {
        switch PersonalAgenda.dayRelation(date,relativeTo:reference) {
        case .today: return "Сегодня (МСК) · "+PersonalAgenda.dateText(date)
        case .tomorrow: return "Завтра (МСК) · "+PersonalAgenda.dateText(date)
        case .past,.later: return PersonalAgenda.dateText(date)
        }
    }

    private func row(_ c:PersonalReaderCase,agenda:Bool,reference:Date) -> some View {
        let number=c.number.trimmingCharacters(in:.whitespacesAndNewlines)
        let court=c.court_name.trimmingCharacters(in:.whitespacesAndNewlines)
        let instance=c.instance.trimmingCharacters(in:.whitespacesAndNewlines)
        return VStack(alignment:.leading,spacing:5) {
            Text("№ "+(number.isEmpty ? "не указан" : number)).font(.headline).foregroundStyle(CourtDesign.text)
                .fixedSize(horizontal:false,vertical:true)
            Text(court.isEmpty ? "Суд не указан" : court)
                .font(.subheadline).foregroundStyle(CourtDesign.muted)
                .fixedSize(horizontal:false,vertical:true)
            if !instance.isEmpty {
                Text(instance).font(.caption).foregroundStyle(CourtDesign.muted)
                    .fixedSize(horizontal:false,vertical:true)
            }
            if let hearing=PersonalHearingDate.parse(c.next_hearing) {
                let d=hearing.date
                let known=hearing.hasKnownTime
                let past=PersonalAgenda.dayRelation(d,relativeTo:reference) == .past
                let label=PersonalAgenda.dateText(d)+(known ? " "+PersonalAgenda.timeText(d)+" · время из снимка, часовой пояс не указан" : " · время не указано")
                if agenda {
                    CourtStatusLabel(icon:"clock",title:known ? PersonalAgenda.timeText(d)+" · время из снимка, часовой пояс не указан" : "Время не указано",emphasis:known)
                } else {
                    CourtStatusLabel(icon:"calendar",title:(past ? "Прошедшая дата в снимке: " : "")+label,emphasis:!past)
                }
            } else {
                CourtStatusLabel(icon:"calendar",title:c.next_hearing.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty ?
                    "Дата следующего заседания в снимке не указана" : "Дата заседания в снимке не распознана",emphasis:!c.next_hearing.isEmpty)
            }
        }.padding(.horizontal,16).padding(.vertical,12)
            .frame(maxWidth:.infinity,alignment:.leading).background(CourtDesign.surface)
            .accessibilityElement(children:.ignore)
            .accessibilityLabel(Text(PersonalCaseSpokenSummary.text(c,reference:reference)))
    }

    private var periodPicker:some View {
        Picker("Период заседаний",selection:$period) {
            ForEach(PersonalAgendaPeriod.allCases,id:\.self) { value in
                Text(periodTitle(value)).tag(value)
            }
        }
        .pickerStyle(.menu)
        .accessibilityLabel(Text("Период заседаний"))
    }

    @ViewBuilder
    private func agenda(_ cases:[PersonalReaderCase]) -> some View {
        // Capture once, so filtering, headings and rows agree even at midnight.
        let reference=Date()
        let result=PersonalAgenda.build(cases:cases,period:period,now:reference)
        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment:.leading,spacing:8) {
                    Text("Период").foregroundStyle(CourtDesign.text).accessibilityHidden(true)
                    periodPicker.frame(maxWidth:.infinity,alignment:.leading)
                }
            } else {
                HStack {
                    Text("Период").foregroundStyle(CourtDesign.text).accessibilityHidden(true)
                    Spacer(minLength:4)
                    periodPicker
                }
            }
        }.padding(16).frame(maxWidth:.infinity,alignment:.leading).background(CourtDesign.surface)
        CourtSectionHeading(title:hasSearchQuery ? "Назначения в выборке" : "Назначения в снимке",detail:String(result.count))
        Text("Периоды считаются по календарной дате Москвы, включая сегодня. Время указано в полученном снимке; его часовой пояс неизвестен.")
            .font(.caption).foregroundStyle(CourtDesign.muted).padding(.horizontal,16).padding(.bottom,8)
        if result.days.isEmpty {
            CourtEmptyState(icon:"calendar",title:hasSearchQuery ? "Нет назначений по этому запросу в выбранном периоде" : "Нет назначений в выбранном периоде",
                            message:hasSearchQuery ? "Измените поисковый запрос или период. В снимке могут быть другие назначения." : "Это только сведения из снимка. Проверьте другой период или данные суда.")
        }
        ForEach(result.days,id:\.day) { day in
            CourtSectionHeading(title:dayTitle(day.day,reference:reference),detail:String(day.cases.count))
            ForEach(Array(day.cases.enumerated()),id:\.offset) { _,c in
                row(c,agenda:true,reference:reference)
                Divider().overlay(CourtDesign.line).padding(.leading,16)
            }
        }
        if result.withoutDate>0 || result.pastDate>0 {
            VStack(alignment:.leading,spacing:4) {
                if result.withoutDate>0 {
                    CourtStatusLabel(icon:"calendar.badge.questionmark",title:(hasSearchQuery ? "В выборке дел без указанной или распознанной даты: " : "Дел без указанной или распознанной даты: ")+String(result.withoutDate))
                }
                if result.pastDate>0 {
                    CourtStatusLabel(icon:"clock.arrow.circlepath",title:(hasSearchQuery ? "В выборке дел с прошедшей датой: " : "Дел с прошедшей датой в снимке: ")+String(result.pastDate))
                }
                Text(hasSearchQuery ? "Счётчики относятся к найденным делам. Их можно найти в реестре. Отсутствие новой даты не подтверждает отсутствие заседаний." : "Эти дела можно найти в реестре. Отсутствие новой даты не подтверждает отсутствие заседаний.")
                    .font(.caption).foregroundStyle(CourtDesign.muted)
            }.frame(maxWidth:.infinity,alignment:.leading).padding(16).background(CourtDesign.raised)
        }
    }

    var body:some View {
        let state=reader.presentationState(foreground:phase == .active)
        NavigationStack {
            ScrollView {
                LazyVStack(alignment:.leading,spacing:0) {
                    CourtBrandHeader(title:hearingsOnly ? "Заседания" : "Реестр дел",
                                     subtitle:"Личный просмотр · данные с компьютера")
                    PersonalReaderStatus(reader:reader).padding(12)
                    if state.mayShowSnapshot,let snapshot=reader.snapshot {
                        if hearingsOnly {
                            agenda(matching)
                        } else {
                            let reference=Date()
                            let entries=matching.map { c in
                                (record:c,date:PersonalHearingDate.parse(c.next_hearing)?.date ?? .distantFuture)
                            }.sorted { lhs,rhs in
                                (lhs.date,lhs.record.number)<(rhs.date,rhs.record.number)
                            }.map { $0.record }
                            CourtSectionHeading(title:hasSearchQuery ? "Дела в выборке" : "Дела в снимке",detail:String(entries.count))
                            if entries.isEmpty {
                                CourtEmptyState(icon:"folder",title:"Нет записей в выборке",
                                                message:hasSearchQuery ? "Измените поисковый запрос. В снимке могут быть другие дела." : "Отсутствие записи в снимке не подтверждает отсутствие событий на сайте суда.")
                            }
                            ForEach(Array(entries.enumerated()),id:\.offset) { _,c in
                                row(c,agenda:false,reference:reference)
                                Divider().overlay(CourtDesign.line).padding(.leading,16)
                            }
                        }
                        Text("Снимок на "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(snapshot.generated)))+" МСК")
                            .font(.caption).foregroundStyle(CourtDesign.muted).padding(12)
                    } else if state == .checking {
                        CourtEmptyState(icon:"clock",title:"Проверяем доступ",
                                        message:"Сведения появятся после проверки подписки и снимка.")
                    } else if state == .confirmedEmpty {
                        CourtEmptyState(icon:"tray",title:"Снимка пока нет",
                                        message:"Доступ подтверждён. Сформируйте снимок на ПК и обновите сведения.")
                    } else {
                        CourtEmptyState(icon:"lock.shield",title:"Сведения не показаны",
                                        message:state == .unconfigured ? "В этой версии приложения не настроен адрес сервера. Подключение пока недоступно." :
                                            reader.paired ? "Обновите сведения. Если сервер не подтвердит доступ, проверьте подключение на компьютере." :
                                            "Подключите телефон в разделе «Аккаунт».")
                    }
                }
            }.background(CourtDesign.canvas)
                .navigationTitle(hearingsOnly ? "Заседания" : "Дела")
                .searchable(text:$query,prompt:"Номер дела или суд")
                .onChange(of:phase) { value in if value != .active { query="" } }
                .onChange(of:state.mayShowSnapshot) { value in if !value { query="" } }
                .refreshable { await reader.refreshAndWait() }
                .toolbar { Button { reader.refresh() } label: { Label("Обновить",systemImage:"arrow.clockwise") } }
        }
    }
}

@MainActor
struct PersonalReaderStatus:View {
    @ObservedObject var reader:PersonalMobileReader
    var transitionPending=false
    @Environment(\.scenePhase) private var phase
    var body:some View {
        let state=reader.presentationState(foreground:phase == .active,transitionPending:transitionPending)
        VStack(alignment:.leading,spacing:6) {
            if state == .checking {
                HStack { ProgressView(); Text("Проверяем доступ и снимок").font(.footnote) }
            }
            if let message=reader.message {
                CourtStatusLabel(icon:"exclamationmark.triangle",title:message,emphasis:true)
            }
            if state.mayShowAccess,let a=reader.access {
                CourtStatusLabel(icon:"checkmark.shield",title:"Доступ подтверждён: "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.checked_at)))+" МСК")
                if state.mayShowSnapshot,let s=reader.snapshot {
                    CourtStatusLabel(icon:"clock",title:"Снимок на "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(s.generated)))+" МСК")
                    // Compare the displayed minutes. This is a clock warning only.
                    if s.generated / 60 > a.checked_at / 60 {
                        CourtStatusLabel(icon:"exclamationmark.triangle",title:"Время снимка позже проверки доступа. Проверьте часы на ПК.",emphasis:true)
                    } else if s.isStale(checkedAt:a.checked_at) {
                        CourtStatusLabel(icon:"exclamationmark.triangle",title:"На момент проверки снимок старше 45 минут. Проверьте обновление на ПК.",emphasis:true)
                    }
                } else {
                    CourtStatusLabel(icon:"clock",title:"Подтверждённого снимка пока нет",emphasis:true)
                }
                Text("Снимок не является подтверждением непрерывной работы мониторинга.")
                    .font(.caption).foregroundStyle(CourtDesign.muted)
            } else if state != .checking {
                let title = state == .expired ? "По имеющимся данным срок разрешения телефона истёк" :
                    state == .transitionPending ? "Изменение подключения не подтверждено" :
                    state == .unconfigured ? "Адрес сервера не настроен в этой версии" : "Нет подтверждённого доступа"
                CourtStatusLabel(icon:"lock",title:title,emphasis:true)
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
        let state=reader.presentationState(foreground:phase == .active,transitionPending:scanning || disconnecting)
        NavigationStack {
            ScrollView {
                VStack(alignment:.leading,spacing:0) {
                    CourtBrandHeader(title:"Личный аккаунт",subtitle:"Подключение и состояние подписки")
                    PersonalReaderStatus(reader:reader,transitionPending:scanning || disconnecting).padding(12)
                    CourtSectionHeading(title:"Подписка и доступ")
                    VStack(alignment:.leading,spacing:8) {
                        if state.mayShowAccess,let a=reader.access {
                            Text("Доступ подтверждён сервером").font(.headline).foregroundStyle(CourtDesign.text)
                            Text("Подписка до "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.subscription_until)))+" МСК")
                                .foregroundStyle(CourtDesign.muted)
                            Text("Разрешение телефона до "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.access_until)))+" МСК")
                                .foregroundStyle(CourtDesign.muted)
                        } else {
                            Text("Статус подписки не подтверждён").font(.headline).foregroundStyle(CourtDesign.text)
                            Text("Обновите сведения после подключения.").foregroundStyle(CourtDesign.muted)
                        }
                    }.frame(maxWidth:.infinity,alignment:.leading).padding(16).background(CourtDesign.surface)
                    CourtSectionHeading(title:"Подключение телефона")
                    VStack(alignment:.leading,spacing:12) {
                        if !reader.configured {
                            Text("В этой версии приложения не настроен адрес сервера. Подключение пока недоступно.")
                                .foregroundStyle(CourtDesign.muted)
                        } else {
                            Text(reader.paired ? "Можно обновить код того же подключения. Для другого подключения сначала отключите текущее. При смене сеанса на компьютере доступ телефона может быть прекращён раньше указанного срока." :
                                 "Код формируется в личном кабинете на компьютере. Это разрешение только на просмотр; доступ телефона зависит от действующего подключения на компьютере.")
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
                                Button("Отключить на этом телефоне",role:.destructive) { disconnecting=true }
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
            .confirmationDialog("Удалить подключение с этого телефона?",isPresented:$disconnecting,titleVisibility:.visible) {
                Button("Удалить подключение",role:.destructive) { code=""; reader.disconnect() }
                Button("Отмена",role:.cancel) {}
            } message: { Text("Будут удалены только данные подключения на этом телефоне. Серверный доступ отзывается в личном кабинете на компьютере.") }
        }
    }
}
#endif
