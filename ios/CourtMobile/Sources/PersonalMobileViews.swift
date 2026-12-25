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
    @State private var period:PersonalAgendaPeriod = .upcoming
    @State private var anchor:Date?=nil
    @Environment(\.scenePhase) private var phase

    private var matching:[PersonalReaderCase] {
        let needle=query.trimmingCharacters(in:.whitespacesAndNewlines).lowercased()
        return (reader.snapshot?.cases ?? []).filter { c in
            needle.isEmpty || [c.number,c.court_name,c.instance].contains { $0.lowercased().contains(needle) }
        }
    }

    private func periodTitle(_ value:PersonalAgendaPeriod) -> String {
        switch value {
        case .today: return "День (МСК)"
        case .calendarWeek: return "Неделя (пн–вс, МСК)"
        case .nextSevenDays: return "7 дней (МСК)"
        case .thisMonth: return "Месяц (МСК)"
        case .upcoming: return "Все будущие"
        }
    }

    private func dayTitle(_ date:Date) -> String {
        let calendar=PersonalAgenda.calendar
        if calendar.isDateInToday(date) { return "Сегодня (МСК) · "+PersonalAgenda.dateText(date) }
        if calendar.isDateInTomorrow(date) { return "Завтра (МСК) · "+PersonalAgenda.dateText(date) }
        return PersonalAgenda.dateText(date)
    }

    private func row(_ c:PersonalReaderCase,agenda:Bool) -> some View {
        VStack(alignment:.leading,spacing:5) {
            Text("№ "+(c.number.isEmpty ? "не указан" : c.number)).font(.headline).foregroundStyle(CourtDesign.text)
            Text(c.court_name.isEmpty ? "Суд не указан" : c.court_name)
                .font(.subheadline).foregroundStyle(CourtDesign.muted)
            if !c.instance.isEmpty { Text(c.instance).font(.caption).foregroundStyle(CourtDesign.muted) }
            if let hearing=PersonalHearingDate.parse(c.next_hearing) {
                let d=hearing.date
                let known=hearing.hasKnownTime
                let past=PersonalAgenda.calendar.startOfDay(for:d)<PersonalAgenda.calendar.startOfDay(for:Date())
                let label=PersonalAgenda.dateText(d)+(known ? " "+PersonalAgenda.timeText(d)+" · пояс не указан" : " · время не указано")
                if agenda {
                    let timeLabel=known ? PersonalAgenda.timeText(d)+" · пояс не указан" : "Время не указано"
                    CourtStatusLabel(icon:past ? "clock.arrow.circlepath" : "clock",
                                     title:(past ? "Прошедшая дата в снимке · " : "")+timeLabel,
                                     emphasis:known && !past)
                } else {
                    CourtStatusLabel(icon:"calendar",title:(past ? "Прошедшая дата в снимке: " : "")+label,emphasis:!past)
                }
            } else {
                CourtStatusLabel(icon:"calendar",title:c.next_hearing.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty ?
                    "Дата следующего заседания в снимке не указана" : "Дата заседания в снимке не распознана",emphasis:!c.next_hearing.isEmpty)
            }
        }.padding(.horizontal,16).padding(.vertical,12)
            .frame(maxWidth:.infinity,alignment:.leading).background(CourtDesign.surface)
            .accessibilityElement(children:.combine)
    }

    @ViewBuilder
    private func agenda(_ cases:[PersonalReaderCase]) -> some View {
        let now=Date()
        let selected=anchor ?? now
        let result=PersonalAgenda.build(cases:cases,period:period,now:now,anchor:anchor)
        HStack {
            Text("Период").foregroundStyle(CourtDesign.text)
            Spacer()
            Picker("Период заседаний",selection:$period) {
                ForEach(PersonalAgendaPeriod.allCases,id:\.self) { value in
                    Text(periodTitle(value)).tag(value)
                }
            }
            .pickerStyle(.menu)
            .onChange(of:period) { _ in anchor=nil }
        }.padding(16).background(CourtDesign.surface)
        if let range=PersonalAgenda.window(period:period,anchor:selected) {
            let previous=PersonalAgenda.adjacentAnchor(period:period,anchor:selected,direction:-1)
            let next=PersonalAgenda.adjacentAnchor(period:period,anchor:selected,direction:1)
            VStack(spacing:8) {
                Text(range.title).font(.headline).foregroundStyle(CourtDesign.text)
                    .accessibilityLabel(Text("Выбранный период: "+range.title))
                HStack {
                    Button { if let previous=previous { anchor=previous } } label: {
                        Image(systemName:"chevron.left").frame(minWidth:44,minHeight:44)
                    }.disabled(previous==nil).accessibilityLabel("Предыдущий период")
                    Spacer()
                    Button("Сегодня") { anchor=nil }
                    Spacer()
                    Button { if let next=next { anchor=next } } label: {
                        Image(systemName:"chevron.right").frame(minWidth:44,minHeight:44)
                    }.disabled(next==nil).accessibilityLabel("Следующий период")
                }
            }.padding(.horizontal,16).padding(.bottom,8).background(CourtDesign.surface)
        }
        CourtSectionHeading(title:"Назначения в снимке",detail:String(result.count))
        Text("Периоды считаются по дате Москвы. Время по данным суда; часовой пояс не указан.")
            .font(.caption).foregroundStyle(CourtDesign.muted).padding(.horizontal,16).padding(.bottom,8)
        if result.days.isEmpty {
            CourtEmptyState(icon:"calendar",title:"Нет назначений в выбранном периоде",
                            message:"Это только сведения из снимка. Проверьте другой период или данные суда.")
        }
        ForEach(result.days,id:\.day) { day in
            CourtSectionHeading(title:dayTitle(day.day),detail:String(day.cases.count))
            ForEach(Array(day.cases.enumerated()),id:\.offset) { _,c in
                row(c,agenda:true)
                Divider().overlay(CourtDesign.line).padding(.leading,16)
            }
        }
        if result.withoutDate>0 || result.pastDate>0 {
            VStack(alignment:.leading,spacing:4) {
                if result.withoutDate>0 {
                    CourtStatusLabel(icon:"calendar.badge.questionmark",title:"Дел без указанной или распознанной даты: "+String(result.withoutDate))
                }
                if result.pastDate>0 {
                    CourtStatusLabel(icon:"clock.arrow.circlepath",title:"Дел с прошедшей датой в снимке: "+String(result.pastDate))
                }
                Text("Эти дела можно найти в реестре. Отсутствие новой даты не подтверждает отсутствие заседаний.")
                    .font(.caption).foregroundStyle(CourtDesign.muted)
            }.frame(maxWidth:.infinity,alignment:.leading).padding(16).background(CourtDesign.raised)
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
                        if hearingsOnly {
                            agenda(matching)
                        } else {
                            let entries=PersonalAgenda.registryOrder(cases:matching)
                            CourtSectionHeading(title:"Дела в снимке",detail:String(entries.count))
                            if entries.isEmpty {
                                CourtEmptyState(icon:"folder",title:"Нет записей в выборке",
                                                message:"Отсутствие записи в снимке не подтверждает отсутствие событий на сайте суда.")
                            }
                            ForEach(Array(entries.enumerated()),id:\.offset) { _,c in
                                row(c,agenda:false)
                                Divider().overlay(CourtDesign.line).padding(.leading,16)
                            }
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
                .onChange(of:phase) { value in if value != .active { query=""; anchor=nil } }
                .onChange(of:reader.paired) { value in if !value { query=""; anchor=nil } }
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
