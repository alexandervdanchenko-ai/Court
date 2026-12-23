#if COURTMON_PERSONAL_MOBILE
import AVFoundation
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
        .tint(CourtDesign.accent)
        .preferredColorScheme(.light)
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
    @State private var registryFilter:PersonalRegistryFilter = .all
    @State private var selection:PersonalReaderSelection?
    @State private var showDetail=false
    @Environment(\.scenePhase) private var phase

    private var matching:[PersonalReaderCase] {
        let needle=query.trimmingCharacters(in:.whitespacesAndNewlines).lowercased()
        return (reader.snapshot?.cases ?? []).filter { c in
            needle.isEmpty || [c.number,c.court_name,c.instance].contains { $0.lowercased().contains(needle) }
        }
    }

    private func registryTitle(_ value:PersonalRegistryFilter) -> String {
        switch value {
        case .all: return "Все дела"
        case .upcoming: return "Сегодня и позже"
        case .withoutDate: return "Без даты"
        case .pastDate: return "Прошедшая дата"
        }
    }

    private func registryMatches(_ cases:[PersonalReaderCase]) -> [PersonalReaderCase] {
        let today=PersonalAgenda.calendar.startOfDay(for:Date())
        return cases.filter { registryFilter.includes($0,today:today) }
    }

    private func periodTitle(_ value:PersonalAgendaPeriod) -> String {
        switch value {
        case .today: return "Сегодня (МСК)"
        case .nextSevenDays: return "7 дней (МСК)"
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
        Button {
            guard phase == .active,reader.checked,reader.access != nil,!reader.loading,
                  let snapshot=reader.snapshot,
                  let selected=PersonalReaderSelection(record:c,snapshot:snapshot) else { return }
            selection=selected
            showDetail=true
        } label: {
            HStack(alignment:.center,spacing:12) {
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
                    CourtStatusLabel(icon:"clock",title:known ? PersonalAgenda.timeText(d)+" · пояс не указан" : "Время не указано",emphasis:known)
                } else {
                    CourtStatusLabel(icon:"calendar",title:(past ? "Прошедшая дата в снимке: " : "")+label,emphasis:!past)
                }
            } else {
                CourtStatusLabel(icon:"calendar",title:c.next_hearing.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty ?
                    "Дата следующего заседания в снимке не указана" : "Дата заседания в снимке не распознана",warning:!c.next_hearing.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty)
            }
                }.frame(maxWidth:.infinity,alignment:.leading)
                Image(systemName:"chevron.right").font(.footnote.weight(.semibold))
                    .foregroundStyle(CourtDesign.muted).accessibilityHidden(true)
            }.padding(.horizontal,16).padding(.vertical,12)
                .frame(maxWidth:.infinity,minHeight:44,alignment:.leading)
                .background(CourtDesign.surface).contentShape(Rectangle())
        }.buttonStyle(.plain)
            .accessibilityElement(children:.combine)
            .accessibilityHint("Открыть сведения о деле")
    }

    @ViewBuilder
    private func agenda(_ cases:[PersonalReaderCase]) -> some View {
        let result=PersonalAgenda.build(cases:cases,period:period)
        HStack {
            Text("Период").foregroundStyle(CourtDesign.text)
            Spacer()
            Picker("Период заседаний",selection:$period) {
                ForEach(PersonalAgendaPeriod.allCases,id:\.self) { value in
                    Text(periodTitle(value)).tag(value)
                }
            }
            .pickerStyle(.menu)
        }.padding(16).background(CourtDesign.surface)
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

    @ViewBuilder
    private func registry(_ cases:[PersonalReaderCase]) -> some View {
        let filtered=registryMatches(cases)
        VStack(alignment:.leading,spacing:2) {
            Text("Дата заседания").font(.caption).foregroundStyle(CourtDesign.muted)
            Picker("Фильтр по дате заседания",selection:$registryFilter) {
                ForEach(PersonalRegistryFilter.allCases,id:\.self) { value in
                    Text(registryTitle(value)).tag(value)
                }
            }
            .pickerStyle(.menu)
            .frame(minHeight:44)
        }.frame(maxWidth:.infinity,alignment:.leading)
            .padding(.horizontal,16).padding(.vertical,4).background(CourtDesign.surface)
        if registryFilter == .withoutDate || registryFilter == .pastDate {
            Text(registryFilter == .withoutDate ?
                 "Дата отсутствует или не распознана в снимке." :
                 "Прошедшая дата в снимке не подтверждает, что заседание состоялось.")
                .font(.caption).foregroundStyle(CourtDesign.muted).padding(.horizontal,16).padding(.vertical,8)
        }
        if filtered.isEmpty {
            CourtEmptyState(icon:"line.3.horizontal.decrease.circle",title:"Нет дел по этому фильтру",
                            message:"Выберите другой фильтр даты. Реестр не меняется.")
            Button { registryFilter = .all } label: {
                Label("Показать все даты",systemImage:"line.3.horizontal.decrease.circle")
                    .frame(minHeight:44)
            }.buttonStyle(.bordered).padding(.horizontal,16)
        } else {
            let entries=filtered.map { c in
                (record:c,date:PersonalHearingDate.parse(c.next_hearing)?.date ?? .distantFuture)
            }.sorted { lhs,rhs in
                (lhs.date,lhs.record.number)<(rhs.date,rhs.record.number)
            }.map { $0.record }
            CourtSectionHeading(title:"Дела в снимке",detail:String(entries.count))
            ForEach(Array(entries.enumerated()),id:\.offset) { _,c in
                row(c,agenda:false)
                Divider().overlay(CourtDesign.line).padding(.leading,16)
            }
        }
    }

    var body:some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment:.leading,spacing:0) {
                    CourtBrandHeader(title:hearingsOnly ? "Заседания" : "Реестр дел",
                                     subtitle:"Личный просмотр · данные с компьютера")
                    PersonalReaderStatus(reader:reader).padding(12)
                    if !reader.configured {
                        CourtEmptyState(icon:"exclamationmark.triangle",title:"Сервер пока не настроен",
                                        message:"Эта сборка не подключена к серверу личного просмотра. Сведения не запрашиваются.",warning:true)
                    } else if reader.loading {
                        CourtEmptyState(icon:"clock",title:"Проверяем доступ",
                                        message:"Сведения появятся после проверки подписки и снимка.")
                    } else if reader.checked,reader.access != nil,let snapshot=reader.snapshot {
                        if snapshot.cases.isEmpty {
                            CourtEmptyState(icon:"tray",title:"В снимке пока нет дел",
                                            message:"Обновите данные после формирования снимка на ПК. Это не означает отсутствия дел в судах.")
                        } else if matching.isEmpty {
                            CourtEmptyState(icon:"magnifyingglass",title:"Нет совпадений",
                                            message:"Измените запрос. Поиск выполняется только по подтверждённому снимку.")
                        } else if hearingsOnly {
                            agenda(matching)
                        } else {
                            registry(matching)
                        }
                        Text("Снимок на "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(snapshot.generated))))
                            .font(.caption).foregroundStyle(CourtDesign.muted).padding(12)
                    } else if reader.checked,reader.access != nil {
                        CourtEmptyState(icon:"tray",title:"Снимка пока нет",
                                        message:"Доступ подтверждён. Сформируйте снимок на ПК и обновите сведения.")
                    } else if reader.paired {
                        CourtEmptyState(icon:"lock.shield",title:"Доступ не подтверждён",
                                        message:"Обновите статус. При повторном отказе проверьте подключение телефона на ПК.",warning:true)
                    } else {
                        CourtEmptyState(icon:"link",title:"Телефон не подключён",
                                        message:"Добавьте код подключения в разделе «Аккаунт».")
                    }
                }
            }.background(CourtDesign.canvas)
                .navigationTitle(hearingsOnly ? "Заседания" : "Дела")
                .searchable(text:$query,prompt:"Номер дела или суд")
                .onChange(of:phase) { value in
                    if value != .active { query=""; selection=nil; showDetail=false }
                }
                .onChange(of:reader.paired) { value in
                    if !value { query=""; selection=nil; showDetail=false }
                }
                .onChange(of:showDetail) { value in if !value { selection=nil } }
                .navigationDestination(isPresented:$showDetail) {
                    PersonalCaseDetail(reader:reader,selection:selection)
                }
                .onChange(of:reader.message) { value in if value != nil && !reader.checked { query="" } }
                .onChange(of:reader.loading) { value in if !value && !reader.checked { query="" } }
                .refreshable { await reader.refreshAndWait() }
                .toolbar {
                    Button { reader.refresh() } label: { Label("Обновить",systemImage:"arrow.clockwise") }
                        .disabled(reader.loading || !reader.configured)
                        .accessibilityLabel("Обновить сведения")
                }
        }
    }
}

/// Navigation state stores no case fields. Display only an entry resolved
/// against the same currently authorized snapshot; hide during refresh.
@MainActor
private struct PersonalCaseDetail: View {
    @ObservedObject var reader:PersonalMobileReader
    let selection:PersonalReaderSelection?
    @Environment(\.scenePhase) private var phase

    private func detailField(_ title:String,_ value:String) -> some View {
        VStack(alignment:.leading,spacing:4) {
            Text(title).font(.caption).foregroundStyle(CourtDesign.muted)
            Text(value).font(.body).foregroundStyle(CourtDesign.text)
                .fixedSize(horizontal:false,vertical:true)
        }.padding(.horizontal,16).padding(.vertical,10)
            .frame(maxWidth:.infinity,alignment:.leading)
            .background(CourtDesign.surface)
            .accessibilityElement(children:.combine)
    }

    var body:some View {
        ScrollView {
            VStack(alignment:.leading,spacing:0) {
                if phase == .active,reader.checked,reader.access != nil,!reader.loading,
                   let snapshot=reader.snapshot,
                   let record=selection?.resolve(in:snapshot) {
                    CourtSectionHeading(title:"Сведения о деле")
                    detailField("Вид судебного события","Не передан в снимке")
                    detailField("Номер дела",record.number.isEmpty ? "Не указан" : record.number)
                    if let hearing=PersonalHearingDate.parse(record.next_hearing) {
                        detailField("Дата",PersonalAgenda.dateText(hearing.date))
                        detailField("Время",hearing.hasKnownTime ? PersonalAgenda.timeText(hearing.date)+" · пояс не указан" : "Не указано")
                    } else {
                        detailField("Дата",record.next_hearing.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty ? "Не указана" : "Не распознана")
                        detailField("Время","Не подтверждено")
                    }
                    detailField("Суд",record.court_name.isEmpty ? "Не указан" : record.court_name)
                    detailField("Инстанция",record.instance.isEmpty ? "Не указана" : record.instance)
                    detailField("Кабинет / зал","Не передан в снимке")
                    detailField("Истец","Не передан в снимке")
                    detailField("Ответчик","Не передан в снимке")
                    detailField("Официальная ссылка суда","Не передана в снимке")
                    Text("Сведения ограничены текущим форматом защищённой синхронизации. Отсутствие поля не означает отсутствие данных на сайте суда.")
                        .font(.caption).foregroundStyle(CourtDesign.muted).padding(16)
                } else if phase != .active {
                    CourtEmptyState(icon:"lock.shield",title:"Сведения скрыты",
                                    message:"Откройте приложение, чтобы повторно проверить доступ.")
                } else if reader.loading {
                    CourtEmptyState(icon:"clock",title:"Проверяем доступ",
                                    message:"Сведения скрыты до подтверждения снимка.")
                } else {
                    CourtEmptyState(icon:"tray",title:"Карточка недоступна",
                                    message:"Если снимок обновился, вернитесь к списку и откройте дело снова.")
                }
            }
        }.background(CourtDesign.canvas)
            .navigationTitle("Карточка дела")
            .navigationBarTitleDisplayMode(.inline)
            .privacySensitive()
    }
}

@MainActor
struct PersonalReaderStatus:View {
    @ObservedObject var reader:PersonalMobileReader
    var body:some View {
        VStack(alignment:.leading,spacing:6) {
            if !reader.configured {
                CourtStatusLabel(icon:"exclamationmark.triangle",title:"Сервер не настроен",warning:true)
            } else if reader.loading {
                HStack(spacing:8) {
                    ProgressView()
                    Text("Проверяем доступ и снимок").font(.footnote).foregroundStyle(CourtDesign.text)
                }
                .accessibilityElement(children:.combine)
            } else if reader.checked,let a=reader.access {
                CourtStatusLabel(icon:"checkmark.shield",title:"Доступ подтверждён: "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.checked_at))))
                if let s=reader.snapshot {
                    CourtStatusLabel(icon:"clock",title:"Снимок на "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(s.generated))))
                    if s.isStale(checkedAt:a.checked_at) {
                        CourtStatusLabel(icon:"exclamationmark.triangle",title:"Снимок старше 45 минут. Проверьте обновление на ПК.",warning:true)
                    }
                } else {
                    CourtStatusLabel(icon:"tray",title:"Подтверждённого снимка пока нет")
                }
                Text("Снимок не является подтверждением непрерывной работы мониторинга.")
                    .font(.caption).foregroundStyle(CourtDesign.muted)
            } else if reader.paired {
                CourtStatusLabel(icon:"lock",title:"Нет подтверждённого доступа",warning:true)
            } else {
                CourtStatusLabel(icon:"link",title:"Телефон не подключён")
            }
            if let message=reader.message {
                CourtStatusLabel(icon:"info.circle",title:message)
            }
        }.frame(maxWidth:.infinity,alignment:.leading).padding(12).background(CourtDesign.raised)
    }
}

private struct PersonalActionLabel: View {
    let title:String
    let icon:String

    var body: some View {
        Label(title,systemImage:icon)
            .font(.body.weight(.medium))
            .frame(maxWidth:.infinity,minHeight:44,alignment:.leading)
            .fixedSize(horizontal:false,vertical:true)
            .contentShape(Rectangle())
    }
}

@MainActor
struct PersonalAccountView:View {
    @ObservedObject var reader:PersonalMobileReader
    @State private var code=""
    @State private var scanning=false
    @State private var disconnecting=false
    @State private var cameraRequesting=false
    @State private var cameraMessage:String?
    @Environment(\.scenePhase) private var phase

    private func openScanner() {
        guard reader.configured,!reader.loading,!cameraRequesting,phase == .active else { return }
        guard AVCaptureDevice.default(for:.video) != nil else {
            cameraMessage="Камера недоступна на этом устройстве. Вставьте код с ПК вручную."
            return
        }
        switch AVCaptureDevice.authorizationStatus(for:.video) {
        case .authorized:
            cameraMessage=nil
            scanning=true
        case .notDetermined:
            // System permission can make the scene inactive. Never open a
            // scanner automatically after the prompt or on foreground resume.
            cameraRequesting=true
            cameraMessage=nil
            Task { @MainActor in
                let allowed=await AVCaptureDevice.requestAccess(for:.video)
                cameraRequesting=false
                cameraMessage=allowed ?
                    "Разрешение получено. Нажмите «Сканировать QR подключения» ещё раз." :
                    "Доступ к камере не разрешён. Вставьте код вручную или разрешите камеру в настройках iPhone."
            }
        case .denied:
            cameraMessage="Доступ к камере не разрешён. Вставьте код вручную или разрешите камеру в настройках iPhone."
        case .restricted:
            cameraMessage="Камера ограничена настройками устройства. Вставьте код с ПК вручную."
        @unknown default:
            cameraMessage="Не удалось проверить разрешение камеры. Вставьте код с ПК вручную."
        }
    }

    var body:some View {
        NavigationStack {
            ScrollView {
                VStack(alignment:.leading,spacing:0) {
                    CourtBrandHeader(title:"Аккаунт",subtitle:"Личное подключение · просмотр без изменения дел")
                    PersonalReaderStatus(reader:reader).padding(12)
                    CourtSectionHeading(title:"Доступ и подписка")
                    VStack(alignment:.leading,spacing:8) {
                        if reader.checked,let a=reader.access {
                            Text("Подписка подтверждена").font(.headline).foregroundStyle(CourtDesign.text)
                            Text("Действует до "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.subscription_until))))
                                .foregroundStyle(CourtDesign.muted)
                            Text("Разрешение телефона до "+DateParse.ru(Date(timeIntervalSince1970:TimeInterval(a.access_until))))
                                .foregroundStyle(CourtDesign.muted)
                        } else {
                            Text("Статус подписки не подтверждён").font(.headline).foregroundStyle(CourtDesign.text)
                            Text(reader.configured ? "Обновите сведения после подключения." : "Сервер личного просмотра не настроен.").foregroundStyle(CourtDesign.muted)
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
                            Text("Код подключения").font(.subheadline.weight(.semibold))
                                .foregroundStyle(CourtDesign.text)
                            SecureField("Вставьте код с ПК",text:$code)
                                .textInputAutocapitalization(.never).autocorrectionDisabled().privacySensitive()
                                .textFieldStyle(.roundedBorder)
                                .frame(minHeight:44)
                                .accessibilityLabel("Код подключения")
                            Button {
                                let entered=code
                                code=""
                                reader.pair(entered)
                            } label: { PersonalActionLabel(title:"Применить код",icon:"link") }
                                .buttonStyle(.borderedProminent).disabled(code.isEmpty || reader.loading)
                            Button { openScanner() } label: { PersonalActionLabel(title:"Сканировать QR подключения",icon:"qrcode.viewfinder") }
                                .buttonStyle(.bordered).disabled(reader.loading || cameraRequesting)
                            if cameraRequesting {
                                HStack(spacing:8) {
                                    ProgressView()
                                    Text("Ожидаем разрешение камеры").font(.footnote)
                                }.foregroundStyle(CourtDesign.muted)
                            }
                            if let message=cameraMessage {
                                CourtStatusLabel(icon:"camera",title:message)
                            }
                            if reader.paired {
                                Button(role:.destructive) { disconnecting=true } label: {
                                    PersonalActionLabel(title:"Отключить телефон",icon:"xmark.circle")
                                }.buttonStyle(.bordered)
                            }
                            Button { reader.refresh() } label: { PersonalActionLabel(title:"Обновить статус",icon:"arrow.clockwise") }
                                .buttonStyle(.bordered).disabled(reader.loading)
                        }
                    }.frame(maxWidth:.infinity,alignment:.leading).padding(16).background(CourtDesign.surface)
                    // Informational availability only. No purchase or download
                    // destination until the official free PC installer page
                    // is verified and its App Store review scope is confirmed.
                    CourtSectionHeading(title:"Программа для Windows")
                    VStack(alignment:.leading,spacing:8) {
                        CourtStatusLabel(icon:"arrow.down.circle",title:"Скачать на компьютер · Скоро")
                        Text("Официальная ссылка на загрузку пока не настроена.")
                            .font(.subheadline).foregroundStyle(CourtDesign.muted)
                    }.frame(maxWidth:.infinity,alignment:.leading).padding(16).background(CourtDesign.surface)
                }
            }
            .background(CourtDesign.canvas)
            .navigationTitle("Аккаунт")
            .onChange(of:phase) { value in
                if value != .active { code=""; scanning=false; disconnecting=false }
            }
            .sheet(isPresented:$scanning) {
                NavigationStack {
                    VStack(spacing:12) {
                        Text("Наведите камеру на QR-код подключения в CourtMonitor на ПК.")
                            .font(.subheadline).foregroundStyle(CourtDesign.text)
                            .padding(.horizontal,16)
                        QRScannerView { value in
                            guard scanning,phase == .active,!reader.loading else { return }
                            scanning=false; code=""; reader.pair(value)
                        }
                        .privacySensitive()
                        Button { scanning=false } label: {
                            PersonalActionLabel(title:"Ввести код вручную",icon:"keyboard")
                        }.buttonStyle(.bordered).padding(.horizontal,16)
                    }.padding(.vertical,12).background(CourtDesign.canvas)
                        .navigationTitle("Подключение по QR")
                        .navigationBarTitleDisplayMode(.inline)
                        .toolbar {
                            ToolbarItem(placement:.cancellationAction) {
                                Button("Закрыть") { scanning=false }
                                    .frame(minHeight:44)
                            }
                        }
                }
            }
            .confirmationDialog("Отключить этот телефон?",isPresented:$disconnecting,titleVisibility:.visible) {
                Button("Отключить",role:.destructive) { code=""; reader.disconnect() }
                Button("Отмена",role:.cancel) {}
            } message: { Text("Локальное подключение удаляется с телефона. Отзыв серверного доступа выполняется на ПК.") }
        }
    }
}
#endif
