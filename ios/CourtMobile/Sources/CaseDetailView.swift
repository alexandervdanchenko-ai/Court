import CourtCore
import SwiftUI

struct CaseDetailView: View {
    @EnvironmentObject var store: Store
    @EnvironmentObject var monitor: PhoneMonitor
    let caseId: String
    @State private var editing = false
    @State private var addingPlan = false
    @State private var addingWrit = false
    @State private var sentCheck = false

    var c: Snapshot.Case? { store.snapshot?.cases.first { $0.id == caseId } }

    var body: some View {
        if let c = c {
            List {
                CourtCaseHero(c: c)
                    .listRowInsets(EdgeInsets())
                    .listRowSeparator(.hidden)
                    .listRowBackground(CourtDesign.surface)
                Section {
                    Info("Суд", c.court)
                    Info("Доверитель", c.client)
                    Info("Статус", c.status)
                    Info("Состояние", c.state)
                    Info("Инстанция", c.instance)
                    Info("Вид", c.category)
                    Info("Судья", c.judge)
                    Info("УИД", c.uid)
                    Info("Ответчик", c.opponent)
                    Info("Стороны", c.parties)
                    Info("Заседание", CourtDesign.hearingLabel(c))
                    Info("Результат", c.result)
                    Info("1-я инстанция", c.fi_number.map { $0 + (c.fi_court.map { " · " + $0 } ?? "") })
                    Info("Группы", (c.groups ?? []).joined(separator: ", "))
                    Info("Примечания", c.notes)
                    Info("Проверено", c.last_checked.map { $0 + ((c.check_error ?? "").isEmpty ? "" : " — \(c.check_error!)") })
                }
                Section {
                    Button { store.command("check", args: ["case": c.g ?? ""]); sentCheck = true } label: {
                        Label(sentCheck ? "Запрос отправлен компьютеру" : "Проверить на сайте суда", systemImage: "arrow.clockwise")
                    }.disabled(sentCheck)
                    if let u = c.url, let url = URL(string: u) {
                        Link(destination: url) { Label("Открыть на сайте суда", systemImage: "safari") }
                    }
                    if let b = c.brief, !b.isEmpty {
                        NavigationLink { BriefView(title: "Анализ дела", text: b) } label: {
                            Label("Анализ дела (сводка)", systemImage: "doc.text.magnifyingglass")
                        }
                    }
                }
                if let ct = c.contacts {
                    Section {
                        ForEach(Array((ct.staff ?? []).enumerated()), id: \.offset) { _, p in
                            VStack(alignment: .leading, spacing: 2) {
                                Text([p.position, p.name].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " — "))
                                Text([p.room.map { "каб. " + $0 }, p.note].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                                    .font(.caption).foregroundStyle(.secondary)
                                PhoneLinks(text: p.phone)
                            }
                        }
                        if !(ct.phones ?? []).isEmpty {
                            VStack(alignment: .leading, spacing: 2) {
                                Text("Суд").font(.caption).foregroundStyle(.secondary)
                                PhoneLinks(text: (ct.phones ?? []).joined(separator: ", "))
                            }
                        }
                        Info("Адрес", ct.address)
                        if let e = ct.email, !e.isEmpty, let u = URL(string: "mailto:" + e) {
                            Link(e, destination: u)
                        }
                    } header: { Text("Контакты суда и аппарата судьи") } footer: {
                        Text(ct.updated.map { "Справочник от " + $0 } ?? "")
                    }
                }
                Section {
                    if let w = monitor.watch(c.id) {
                        if let d = w.lastCheck { Info("Проверено с телефона", DateParse.ru(d)) }
                        if let e = w.lastError { Text(e).font(.caption).foregroundStyle(.orange) }
                        if let h = w.siteHearing { Info("Заседание по сайту суда", h) }
                        ForEach(w.news.prefix(5), id: \.self) { n in Text(n).font(.caption) }
                    }
                    Button { Task { await monitor.run(store: store, only: [c]) } } label: {
                        Label(monitor.running ? "Проверяю…" : "Проверить сайт суда с телефона", systemImage: "antenna.radiowaves.left.and.right")
                    }.disabled(monitor.running)
                } header: { Text("Мониторинг с телефона") }
                Section {
                    ForEach(c.plan ?? []) { p in
                        Button { store.setPlanDone(c, p, !(p.done ?? false)) } label: {
                            HStack(alignment: .top) {
                                Image(systemName: p.done == true ? "checkmark.circle.fill" : "circle")
                                    .foregroundStyle(p.done == true ? Color.green : Color.secondary)
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(p.text ?? "").strikethrough(p.done == true).foregroundStyle(.primary)
                                    Text([p.kind, (p.due ?? "").isEmpty ? nil : "до \(p.due!)", p.source]
                                        .compactMap { $0 }.joined(separator: " · ")).font(.caption).foregroundStyle(.secondary)
                                }
                            }
                        }
                        .swipeActions { Button(role: .destructive) { store.deletePlan(c, p) } label: { Label("Удалить", systemImage: "trash") } }
                    }
                    Button { addingPlan = true } label: { Label("Добавить действие", systemImage: "plus") }
                } header: { Text("План к заседанию") }
                if !(c.deadlines ?? []).isEmpty {
                    Section("Процессуальные сроки") {
                        ForEach(c.deadlines ?? []) { d in
                            Button { store.setDeadlineDone(c, d, !(d.done ?? false)) } label: {
                                HStack {
                                    Image(systemName: d.done == true ? "checkmark.circle.fill" : "clock")
                                        .foregroundStyle(d.done == true ? Color.green : Color.orange)
                                    VStack(alignment: .leading) {
                                        Text(d.title ?? "").foregroundStyle(.primary)
                                        Text("до \(d.dueDate.map { DateParse.ru($0, time: false) } ?? d.due ?? "")" +
                                             ((d.basis ?? "").isEmpty ? "" : " · \(d.basis!)"))
                                            .font(.caption).foregroundStyle(.secondary)
                                    }
                                }
                            }
                        }
                    }
                }
                Section {
                    if let w = c.writ, let t = w.title, !t.isEmpty {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(t.prefix(1).uppercased() + t.dropFirst()).bold()
                                .foregroundStyle(w.state == "delayed" ? Color.red : w.state == "need_request" ? Color.orange : Color.primary)
                            if let d = w.detail, !d.isEmpty { Text(d).font(.callout) }
                            if let tp = w.template { Text("Шаблон обращения: «\(tp)»").font(.caption).foregroundStyle(.secondary) }
                            if w.immediate == true { Text("Немедленное исполнение (ст. 211 ГПК РФ)").font(.caption) }
                        }
                    }
                    ForEach(c.writs ?? []) { w in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(w.kind == "duty" ? "Госпошлина (в бюджет)" : "Взыскателю").font(.subheadline).bold()
                            Text([w.requested.map { "запрошен \($0)" }, w.way, w.ref.map { "№ \($0)" }, w.issued.map { "выдан \($0)" },
                                  w.number, w.recipient, w.sent.map { "направлен \($0)" }, w.received.map { "получен \($0)" }, w.note]
                                .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    Button { addingWrit = true } label: { Label("Отметить запрос или получение", systemImage: "plus") }
                } header: { Text("Исполнительные листы") }
                if !(c.events ?? []).isEmpty {
                    Section("Движение дела" + ((c.events_total ?? 0) > (c.events?.count ?? 0) ? " (последние \(c.events!.count))" : "")) {
                        ForEach(Array((c.events ?? []).reversed().enumerated()), id: \.offset) { _, e in
                            VStack(alignment: .leading, spacing: 2) {
                                Text("\(e.date ?? "") \(e.time ?? "")").font(.caption).foregroundStyle(.secondary)
                                Text(e.name ?? "")
                                if let r = e.result, !r.isEmpty { Text(r).font(.caption) }
                            }
                        }
                    }
                }
                if !(c.acts ?? []).isEmpty {
                    Section("Судебные акты") {
                        ForEach(Array((c.acts ?? []).enumerated()), id: \.offset) { _, a in
                            if let u = a.url, let url = URL(string: u) {
                                Link(a.name ?? "Акт", destination: url)
                            } else {
                                Text(a.name ?? "Акт")
                            }
                        }
                    }
                }
            }
            .listStyle(.plain)
            .scrollContentBackground(.hidden)
            .background(CourtDesign.canvas)
            .navigationTitle("Карточка дела")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { Button("Изменить") { editing = true } }
            .refreshable { await store.reload() }
            .sheet(isPresented: $editing) { EditCaseSheet(c: c) }
            .sheet(isPresented: $addingPlan) { AddPlanSheet(c: c) }
            .sheet(isPresented: $addingWrit) { AddWritSheet(c: c) }
        } else {
            CourtEmptyState(icon: "folder", title: "Дело не найдено", message: "Обновите данные или вернитесь к реестру.")
        }
    }
}

struct Info: View {
    let title: String
    let value: String?
    init(_ title: String, _ value: String?) { self.title = title; self.value = value }

    var body: some View {
        if let v = value, !v.trimmingCharacters(in: .whitespaces).isEmpty {
            VStack(alignment: .leading, spacing: 2) {
                Text(title).font(.caption).foregroundStyle(.secondary)
                Text(v).textSelection(.enabled)
            }
        }
    }
}

struct EditCaseSheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) var dismiss
    let c: Snapshot.Case
    @State private var client = ""
    @State private var status = ""
    @State private var state = ""
    @State private var opponent = ""
    @State private var notes = ""
    @State private var monitored = true

    var body: some View {
        NavigationStack {
            Form {
                TextField("Доверитель", text: $client)
                TextField("Статус (Истец, Ответчик…)", text: $status)
                Picker("Состояние", selection: $state) {
                    ForEach((store.snapshot?.states ?? []) + ((store.snapshot?.states ?? []).contains(state) ? [] : [state]), id: \.self) { Text($0) }
                }
                TextField("Ответчик", text: $opponent)
                Toggle("Отслеживать на сайте суда", isOn: $monitored)
                Section("Примечания") { TextEditor(text: $notes).frame(minHeight: 120) }
            }
            .navigationTitle("№ \(c.shortNumber)")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Отмена") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Сохранить") { save(); dismiss() } }
            }
            .onAppear {
                client = c.client ?? ""; status = c.status ?? ""; state = c.state ?? ""
                opponent = c.opponent ?? ""; notes = c.notes ?? ""; monitored = (c.monitored ?? 1) == 1
            }
        }
    }

    private func save() {
        var v: [String: Any] = [:]
        if client != (c.client ?? "") { v["client"] = client }
        if status != (c.status ?? "") { v["status"] = status }
        if state != (c.state ?? "") { v["state"] = state }
        if opponent != (c.opponent ?? "") { v["opponent"] = opponent }
        if notes != (c.notes ?? "") { v["notes"] = notes }
        if monitored != ((c.monitored ?? 1) == 1) { v["monitored"] = monitored ? 1 : 0 }
        if !v.isEmpty { store.updateCase(c, v) }
    }
}

struct AddPlanSheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) var dismiss
    let c: Snapshot.Case
    static let kinds = ["Возражения / пояснения", "Доказательства", "Ходатайство", "Истребование доказательств",
                        "Допрос свидетеля / стороны", "Тактика", "Документ", "Иное"]
    @State private var kind = AddPlanSheet.kinds[0]
    @State private var text = ""
    @State private var due = ""

    var body: some View {
        NavigationStack {
            Form {
                Picker("Вид", selection: $kind) { ForEach(AddPlanSheet.kinds, id: \.self) { Text($0) } }
                TextField("Действие", text: $text, axis: .vertical)
                TextField("Срок (ДД.ММ.ГГГГ)", text: $due).keyboardType(.numbersAndPunctuation)
            }
            .navigationTitle("План к заседанию")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Отмена") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Добавить") { store.addPlan(c, kind: kind, text: text, due: due); dismiss() }
                        .disabled(text.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
        }
    }
}

struct AddWritSheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) var dismiss
    let c: Snapshot.Case
    static let ways = ["ГАС «Правосудие»", "Личный кабинет mos-gorsud.ru", "Лично в суде", "Почтой", "Иное"]
    @State private var duty = false
    @State private var requested = ""
    @State private var way = AddWritSheet.ways[2]
    @State private var ref = ""
    @State private var issued = ""
    @State private var number = ""
    @State private var received = ""
    @State private var note = ""

    var body: some View {
        NavigationStack {
            Form {
                Toggle("Лист на госпошлину (в бюджет)", isOn: $duty)
                Section("Запрос") {
                    TextField("Заявление подано (ДД.ММ.ГГГГ)", text: $requested).keyboardType(.numbersAndPunctuation)
                    Picker("Способ", selection: $way) { ForEach(AddWritSheet.ways, id: \.self) { Text($0) } }
                    TextField("№ заявления", text: $ref)
                }
                Section("Выдача") {
                    TextField("Выдан (ДД.ММ.ГГГГ)", text: $issued).keyboardType(.numbersAndPunctuation)
                    TextField("Серия и номер листа", text: $number)
                    TextField("Получен (ДД.ММ.ГГГГ)", text: $received).keyboardType(.numbersAndPunctuation)
                }
                TextField("Примечание", text: $note)
            }
            .navigationTitle("Исполнительный лист")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Отмена") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Сохранить") {
                        var v: [String: Any] = ["kind": duty ? "duty" : "main"]
                        for (k, x) in [("requested", requested), ("request_ref", ref), ("issued", issued), ("number", number),
                                       ("received", received), ("note", note)] where !x.isEmpty { v[k] = x }
                        if !requested.isEmpty { v["request_way"] = way }
                        store.addWrit(c, v)
                        dismiss()
                    }
                }
            }
        }
    }
}


/// Телефоны из текста справочника — ссылками для звонка.
struct PhoneLinks: View {
    let text: String?

    var phones: [(String, URL)] {
        (text ?? "").components(separatedBy: CharacterSet(charactersIn: ",;")).compactMap { raw in
            let t = raw.trimmingCharacters(in: .whitespaces)
            var digits = t.components(separatedBy: CharacterSet(charactersIn: "доб").union(.letters)).first ?? t
            digits = digits.filter { $0.isNumber || $0 == "+" }
            if digits.count == 7 { digits = "+7495" + digits }
            else if digits.count == 10 { digits = "+7" + digits }
            else if digits.count == 11, digits.hasPrefix("8") { digits = "+7" + digits.dropFirst() }
            guard digits.count >= 11, let u = URL(string: "tel:" + digits) else { return nil }
            return (t, u)
        }
    }

    var body: some View {
        if phones.isEmpty {
            if let t = text, !t.isEmpty { Text(t).font(.callout) }
        } else {
            ForEach(phones, id: \.0) { p in Link(p.0, destination: p.1).font(.callout) }
        }
    }
}
