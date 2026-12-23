import CourtCore
import SwiftUI

struct HearingsView: View {
    @EnvironmentObject var store: Store

    var days: [(String, [Snapshot.Case])] {
        let start = CourtDesign.moscowCalendar.startOfDay(for: Date())
        let items = (store.snapshot?.cases ?? []).filter { !$0.isArchive && ($0.hearingDate ?? .distantPast) >= start }
            .sorted { $0.hearingDate! < $1.hearingDate! }
        var out: [(String, [Snapshot.Case])] = []
        for c in items {
            let key = Self.dayTitle(c.hearingDate!)
            if let i = out.firstIndex(where: { $0.0 == key }) { out[i].1.append(c) } else { out.append((key, [c])) }
        }
        return out
    }

    static func dayTitle(_ d: Date) -> String {
        let cal = CourtDesign.moscowCalendar
        if cal.isDateInToday(d) { return "Сегодня" }
        if cal.isDateInTomorrow(d) { return "Завтра" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "ru_RU")
        f.timeZone = cal.timeZone
        f.dateFormat = "EEEE, d MMMM"
        return f.string(from: d).capitalized
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    CourtBrandHeader(title: "Заседания", subtitle: "Расписание по последнему снимку · МСК")
                    StatusBanner().padding(.horizontal, 16).padding(.vertical, 10)
                    if days.isEmpty {
                        CourtEmptyState(icon: "calendar", title: store.snapshot == nil ? "Данные не загружены" : "Нет назначений в снимке",
                                        message: "Это не подтверждение отсутствия заседаний на сайте суда. Проверьте актуальность данных.")
                    }
                    ForEach(days, id: \.0) { title, items in
                        CourtSectionHeading(title: title, detail: "\(items.count)")
                        VStack(spacing: 0) {
                            ForEach(items) { c in
                                NavigationLink(value: c.id) {
                                    HStack(alignment: .top, spacing: 12) {
                                        VStack(alignment: .leading, spacing: 4) {
                                            Text(CourtDesign.hearingClock(c))
                                                .font(CourtDesign.hasKnownTime(c.next_hearing) ? .headline : .caption)
                                                .fontWeight(.semibold)
                                                .monospacedDigit()
                                                .foregroundStyle(CourtDesign.burgundy)
                                                .fixedSize(horizontal: false, vertical: true)
                                        }.frame(minWidth: 68, maxWidth: 100, alignment: .leading)
                                        VStack(alignment: .leading, spacing: 5) {
                                            Text("№ \(c.shortNumber)").font(.headline).foregroundStyle(CourtDesign.text)
                                            Text(c.court ?? "Суд не указан").font(.subheadline).foregroundStyle(CourtDesign.muted)
                                            if let client = c.client, !client.isEmpty {
                                                Text(client).font(.caption).foregroundStyle(CourtDesign.muted)
                                            }
                                            let open = (c.plan ?? []).filter { $0.done != true }.count
                                            if open > 0 {
                                                CourtStatusLabel(icon: "checklist", title: "Действий по плану: \(open)")
                                            }
                                        }
                                        Spacer(minLength: 4)
                                        Image(systemName: "chevron.right").font(.caption.weight(.semibold))
                                            .foregroundStyle(CourtDesign.muted).accessibilityHidden(true)
                                    }
                                    .padding(.horizontal, 16).padding(.vertical, 12)
                                    .frame(minHeight: 44).contentShape(Rectangle())
                                    .accessibilityElement(children: .combine)
                                }.buttonStyle(.plain)
                                Divider().overlay(CourtDesign.line).padding(.leading, 16)
                            }
                        }.background(CourtDesign.surface)
                    }
                }
            }
            .background(CourtDesign.canvas)
            .navigationTitle("Заседания")
            .navigationDestination(for: String.self) { id in CaseDetailView(caseId: id) }
            .refreshable { await store.reload() }
        }
    }
}

struct DeadlinesView: View {
    @EnvironmentObject var store: Store

    var deadlines: [(Snapshot.Case, Snapshot.Deadline)] {
        (store.snapshot?.cases ?? []).flatMap { c in (c.deadlines ?? []).filter { $0.done != true }.map { (c, $0) } }
            .sorted { ($0.1.dueDate ?? .distantFuture) < ($1.1.dueDate ?? .distantFuture) }
    }

    var writs: [Snapshot.Case] {
        (store.snapshot?.cases ?? []).filter { ["delayed", "need_request", "requested"].contains($0.writ?.state ?? "") && !$0.isArchive }
    }

    var body: some View {
        NavigationStack {
            List {
                StatusBanner()
                Section("Процессуальные сроки") {
                    if deadlines.isEmpty { Text("Открытых сроков нет").foregroundStyle(.secondary) }
                    ForEach(deadlines, id: \.1.id) { c, d in
                        NavigationLink(value: c.id) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(d.title ?? "").font(.headline)
                                Text("до \(d.dueDate.map { DateParse.ru($0, time: false) } ?? d.due ?? "") · № \(c.shortNumber)")
                                    .foregroundStyle((d.dueDate ?? .distantFuture) < Date().addingTimeInterval(5 * 86400) ? Color.red : Color.primary)
                                Text(c.client ?? "").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                Section("Исполнительные листы") {
                    if writs.isEmpty { Text("Требующих внимания нет").foregroundStyle(.secondary) }
                    ForEach(writs) { c in
                        NavigationLink(value: c.id) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("№ \(c.shortNumber) · \(c.client ?? "")").font(.headline)
                                Text((c.writ?.title ?? "") + ((c.writ?.detail ?? "").isEmpty ? "" : ": \(c.writ!.detail!)"))
                                    .font(.callout).foregroundStyle(c.writ?.state == "delayed" ? Color.red : Color.orange)
                            }
                        }
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .background(CourtDesign.canvas)
            .navigationTitle("Сроки")
            .navigationDestination(for: String.self) { id in CaseDetailView(caseId: id) }
            .refreshable { await store.reload() }
        }
    }
}

struct JournalView: View {
    @EnvironmentObject var store: Store
    @State private var tab = 0

    var body: some View {
        NavigationStack {
            List {
                StatusBanner()
                Picker("", selection: $tab) {
                    Text("Изменения").tag(0); Text("Команды").tag(1); Text("ГАС").tag(2); Text("Мосгорсуд").tag(3)
                }.pickerStyle(.segmented)
                switch tab {
                case 0:
                    ForEach(store.snapshot?.changes ?? []) { ch in
                        let c = store.caseByGid(ch.case)
                        row(title: [ch.kind, c.map { "№ \($0.shortNumber)" }].compactMap { $0 }.joined(separator: " · "),
                            text: ch.text ?? "", note: ch.at ?? "", caseId: c?.id)
                    }
                case 1:
                    ForEach(store.snapshot?.commands ?? []) { cmd in
                        row(title: commandTitle(cmd), text: cmd.result ?? "", note: [cmd.status, cmd.created].compactMap { $0 }.joined(separator: " · "), caseId: nil)
                    }
                case 2:
                    ForEach(store.snapshot?.gas ?? []) { a in
                        let c = store.caseByGid(a.case)
                        row(title: "№ \(a.number ?? "") от \(a.date ?? "")", text: [a.kind, a.status].compactMap { $0 }.joined(separator: " — "),
                            note: [a.court, c.map { "дело № \($0.shortNumber)" } ?? a.case_number].compactMap { $0 }.joined(separator: " · "),
                            caseId: c?.id)
                    }
                default:
                    ForEach(store.snapshot?.mos_lk ?? []) { a in
                        let c = store.caseByGid(a.case)
                        row(title: (a.kind == "access" ? "Ходатайство об ознакомлении" : "Документ") + " № \(a.number ?? "")",
                            text: a.status ?? "", note: [a.filed, a.court].compactMap { $0 }.joined(separator: " · "), caseId: c?.id)
                    }
                }
            }
            .scrollContentBackground(.hidden)
            .background(CourtDesign.canvas)
            .navigationTitle("Журнал")
            .navigationDestination(for: String.self) { id in CaseDetailView(caseId: id) }
            .refreshable { await store.reload() }
        }
    }

    func commandTitle(_ c: Snapshot.Command) -> String {
        switch c.kind {
        case "check": return "Проверить дело"
        case "check_all": return "Проверить все дела"
        case "add_case": return "Добавить дело"
        default: return c.kind ?? "Команда"
        }
    }

    @ViewBuilder
    func row(title: String, text: String, note: String, caseId: String?) -> some View {
        let content = VStack(alignment: .leading, spacing: 2) {
            Text(title).font(.subheadline).bold()
            if !text.isEmpty { Text(text).font(.callout) }
            if !note.isEmpty { Text(note).font(.caption).foregroundStyle(.secondary) }
        }
        if let id = caseId { NavigationLink(value: id) { content } } else { content }
    }
}

struct SettingsView: View {
    @EnvironmentObject var store: Store
    @EnvironmentObject var monitor: PhoneMonitor
    @State private var picking = false
    @State private var confirmReset = false
    @State private var checkAllSent = false

    var body: some View {
        NavigationStack {
            Form {
                Section("Данные") {
                    LabeledContent("Снимок от", value: store.snapshot?.generated ?? "—")
                    LabeledContent("Компьютер", value: store.snapshot?.node_name ?? "—")
                    LabeledContent("Версия программы", value: store.snapshot?.app_version ?? "—")
                    LabeledContent("Дел", value: "\(store.snapshot?.cases.count ?? 0)")
                    LabeledContent("Правок ждут компьютера", value: "\(store.pendingCount)")
                    Button("Обновить сейчас") { Task { await store.reload() } }
                }
                Section("Мониторинг с телефона") {
                    Toggle("Проверять дела в фоне", isOn: $monitor.enabled)
                    LabeledContent("Последняя проверка", value: monitor.lastRun.map { DateParse.ru($0) } ?? "—")
                    Button(monitor.running ? "Проверяю \(monitor.progress.done) из \(monitor.progress.total)…" : "Проверить все дела сейчас") {
                        Task { await monitor.run(store: store) }
                    }.disabled(monitor.running)
                    Text("Телефон сам читает карточки дел на сайтах судов: о новом сообщает уведомлением и просит компьютер загрузить сведения в программу. Как часто проверять в фоне, решает iOS (обычно несколько раз в день, при подключении к сети и зарядке — чаще).")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Section("Команды компьютеру") {
                    Button(checkAllSent ? "Запрос отправлен" : "Проверить все дела на сайтах судов") {
                        store.command("check_all", args: [:]); checkAllSent = true
                    }.disabled(checkAllSent)
                    Text("Выполняет один из включённых компьютеров при ближайшей синхронизации. Вход в ГАС «Правосудие» и на mos-gorsud.ru — только на компьютере.")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Section("Напоминания") {
                    Button("Разрешить уведомления") { Reminders.requestAccess(then: { Reminders.schedule(store.snapshot) }) }
                    Text("Заседания — накануне в 19:00 и за 2 часа; сроки — за 3 дня и в последний день в 9:00 (по московскому времени).")
                        .font(.footnote).foregroundStyle(.secondary)
                }
                Section("Подключение") {
                    Picker("Режим", selection: Binding(get: { store.selection }, set: { store.selectTransport($0) })) {
                        if store.canSelect(.wifi) { Text("Wi-Fi").tag(TransportSelection.wifi) }
                        if store.canSelect(.relay) { Text("Relay").tag(TransportSelection.relay) }
                        if store.canSelect(.telegram) { Text("Telegram").tag(TransportSelection.telegram) }
                        if store.canSelect(.auto) { Text("Автоматически").tag(TransportSelection.auto) }
                        if store.canSelect(.legacy) { Text("OneDrive / gist").tag(TransportSelection.legacy) }
                    }
                    LabeledContent("Канал связи", value: store.transport)
                    if store.wifiURL != nil {
                        LabeledContent("Wi-Fi", value: store.wifiURL?.host ?? "—")
                        LabeledContent("Узел компьютера", value: store.wifiPCNode ?? "—")
                        Button("Найти адрес по Bonjour") { Task { await store.reconnectWifi() } }
                    }
                    if store.relay != nil {
                        LabeledContent("Relay", value: store.relay?.host ?? "—")
                    }
                    if store.wifiURL != nil || store.relay != nil || store.telegramBotUserID != nil {
                        LabeledContent("Пакетов в общей очереди", value: "\(store.syncQueueCount)")
                    }
                    LabeledContent("Папка", value: store.folderURL?.lastPathComponent ?? "—")
                    LabeledContent("Узел телефона", value: store.node)
                    if let error = store.error {
                        Text(error).font(.footnote).foregroundStyle(.red)
                    }
                    Button("Выбрать другую папку") { picking = true }
                    Button("Отключить телефон", role: .destructive) { confirmReset = true }
                }
                TelegramSetupSection()
            }
            .navigationTitle("Ещё")
            .sheet(isPresented: $picking) { FolderPicker { store.setFolder($0) } }
            .confirmationDialog("Удалить подключение и локальную очередь неприменённых правок?", isPresented: $confirmReset) {
                Button("Отключить", role: .destructive) { store.reset() }
            }
        }
    }
}

/// Сводка «Анализ дела.md»: заголовки, списки и выделение; таблицы — моноширинным шрифтом.
struct BriefView: View {
    let title: String
    let text: String

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 6) {
                ForEach(Array(text.components(separatedBy: "\n").enumerated()), id: \.offset) { _, line in
                    lineView(line)
                }
            }
            .padding()
            .textSelection(.enabled)
        }
        .navigationTitle(title)
        .navigationBarTitleDisplayMode(.inline)
    }

    @ViewBuilder
    func lineView(_ raw: String) -> some View {
        let line = raw.trimmingCharacters(in: .whitespaces)
        if line.hasPrefix("#") {
            let level = line.prefix(while: { $0 == "#" }).count
            Text(inline(String(line.drop(while: { $0 == "#" })).trimmingCharacters(in: .whitespaces)))
                .font(level <= 1 ? .title2.bold() : level == 2 ? .title3.bold() : .headline)
                .padding(.top, 6)
        } else if line.hasPrefix("|") {
            if !line.replacingOccurrences(of: "|", with: "").trimmingCharacters(in: CharacterSet(charactersIn: "-: ")).isEmpty {
                Text(line).font(.system(.caption, design: .monospaced))
            }
        } else if line.hasPrefix("- ") || line.hasPrefix("* ") {
            HStack(alignment: .top, spacing: 6) { Text("•"); Text(inline(String(line.dropFirst(2)))) }
        } else if line.isEmpty {
            Spacer().frame(height: 4)
        } else {
            Text(inline(line))
        }
    }

    func inline(_ s: String) -> AttributedString {
        (try? AttributedString(markdown: s, options: .init(interpretedSyntax: .inlineOnlyPreservingWhitespace))) ?? AttributedString(s)
    }
}
