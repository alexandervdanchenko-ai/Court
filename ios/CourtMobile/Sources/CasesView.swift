import CourtCore
import SwiftUI

struct CasesView: View {
    @EnvironmentObject var store: Store
    @EnvironmentObject var monitor: PhoneMonitor
    @State private var query = ""
    @State private var scope = 0          // 0 — в работе, 1 — все, 2 — архив
    @State private var byClient = true
    @State private var adding = false

    var filtered: [Snapshot.Case] {
        let all = store.snapshot?.cases ?? []
        let q = query.lowercased().replacingOccurrences(of: " ", with: "")
        return all.filter { c in
            switch scope {
            case 0: if c.isArchive { return false }
            case 2: if !c.isArchive { return false }
            default: break
            }
            guard !q.isEmpty else { return true }
            let hay = [c.number, c.uid, c.client, c.court, c.parties, c.notes, c.judge].compactMap { $0 }.joined(separator: " ")
            return hay.lowercased().replacingOccurrences(of: " ", with: "").contains(q)
        }
        .sorted { ($0.hearingDate ?? .distantFuture, $0.shortNumber) < ($1.hearingDate ?? .distantFuture, $1.shortNumber) }
    }

    var sections: [(String, [Snapshot.Case])] {
        guard byClient else { return [("", filtered)] }
        let d = Dictionary(grouping: filtered) { ($0.client ?? "").isEmpty ? "Доверитель не указан" : $0.client! }
        return d.keys.sorted().map { ($0, d[$0]!) }
    }

    var todayCount: Int {
        let calendar = CourtDesign.moscowCalendar
        return (store.snapshot?.cases ?? []).filter { c in
            !c.isArchive && c.hearingDate.map { calendar.isDateInToday($0) } == true
        }.count
    }

    var attentionCount: Int {
        (store.snapshot?.cases ?? []).filter { !$0.isArchive && ($0.check_status == "error" || $0.check_status == "partial") }.count
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    CourtBrandHeader(title: "Реестр дел", subtitle: "Ваше судебное рабочее пространство")
                    StatusBanner().padding(.horizontal, 16).padding(.vertical, 10)
                    if store.snapshot != nil {
                        VStack(alignment: .leading, spacing: 7) {
                            CourtSectionHeading(title: "Сегодня")
                            HStack(alignment: .firstTextBaseline, spacing: 12) {
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(String(todayCount)).font(.title2.weight(.bold)).monospacedDigit()
                                        .foregroundStyle(CourtDesign.text)
                                    Text("Заседаний по снимку").font(.caption).foregroundStyle(CourtDesign.muted)
                                }
                                Spacer(minLength: 4)
                                VStack(alignment: .leading, spacing: 4) {
                                    Text(String(attentionCount)).font(.title2.weight(.bold)).monospacedDigit()
                                        .foregroundStyle(attentionCount > 0 ? CourtDesign.burgundy : CourtDesign.text)
                                    Text("Ошибок проверки").font(.caption).foregroundStyle(CourtDesign.muted)
                                }
                            }.padding(.horizontal, 16).padding(.bottom, 14)
                        }.background(CourtDesign.surface)
                    }
                    Picker("Фильтр дел", selection: $scope) {
                        Text("В работе").tag(0); Text("Все").tag(1); Text("Архив").tag(2)
                    }
                    .pickerStyle(.segmented)
                    .padding(16)
                    CourtSectionHeading(title: "Дела", detail: "\(filtered.count)")
                    if filtered.isEmpty {
                        CourtEmptyState(icon: "folder", title: store.snapshot == nil ? "Данные не загружены" : "Нет дел в выборке",
                                        message: store.snapshot == nil ? "Обновите снимок или проверьте подключение." : "Измените фильтр или поисковый запрос.")
                    }
                    ForEach(sections, id: \.0) { title, items in
                        if !title.isEmpty {
                            CourtSectionHeading(title: title, detail: "\(items.count)")
                        }
                        VStack(spacing: 0) {
                            ForEach(items) { c in
                                NavigationLink(value: c.id) {
                                    CaseRow(c: c)
                                }
                                .buttonStyle(.plain)
                                Divider().overlay(CourtDesign.line).padding(.leading, 16)
                            }
                        }.background(CourtDesign.surface)
                    }
                }
            }
            .background(CourtDesign.canvas)
            .navigationTitle("Дела (\(filtered.count))")
            .navigationDestination(for: String.self) { id in CaseDetailView(caseId: id) }
            .searchable(text: $query, prompt: "Номер, доверитель, суд, стороны")
            .refreshable { await store.reload() }
            .toolbar {
                ToolbarItem(placement: .navigationBarLeading) {
                    Button { byClient.toggle() } label: { Image(systemName: byClient ? "person.2" : "list.bullet") }
                }
                ToolbarItem(placement: .navigationBarTrailing) {
                    HStack {
                        if monitor.running {
                            ProgressView().controlSize(.small)
                            Text("\(monitor.progress.done)/\(monitor.progress.total)").font(.caption)
                        } else {
                            Button { Task { await monitor.run(store: store) } } label: {
                                Image(systemName: "antenna.radiowaves.left.and.right")
                            }
                        }
                        Button { adding = true } label: { Image(systemName: "plus") }
                    }
                }
            }
            .sheet(isPresented: $adding) { AddCaseSheet() }
        }
    }
}

struct CaseRow: View {
    let c: Snapshot.Case

    var body: some View {
        HStack(alignment: .center, spacing: 10) {
            VStack(alignment: .leading, spacing: 5) {
                Text("№ \(c.shortNumber)")
                    .font(.headline)
                    .foregroundStyle(CourtDesign.text)
                Text(c.court ?? "Суд не указан").font(.subheadline)
                    .foregroundStyle(CourtDesign.muted)
                    .fixedSize(horizontal: false, vertical: true)
                if let hearing = CourtDesign.hearingLabel(c) {
                    CourtStatusLabel(icon: "calendar", title: hearing,
                                     emphasis: c.hearingDate.map { $0 >= CourtDesign.moscowCalendar.startOfDay(for: Date()) && $0 < Date().addingTimeInterval(3 * 86400) } ?? false)
                } else if let st = c.state {
                    Text(st).font(.caption).foregroundStyle(CourtDesign.muted)
                }
                if (c.plan ?? []).contains(where: { $0.done != true }) {
                    CourtStatusLabel(icon: "checklist", title: "Есть действия по плану")
                }
                if let w = c.writ?.state, w == "delayed" || w == "need_request" {
                    CourtStatusLabel(icon: "doc.badge.clock", title: "Исполнительный лист требует внимания", emphasis: true)
                }
                if c.check_status == "error" || c.check_status == "partial" {
                    CourtStatusLabel(icon: "exclamationmark.triangle", title: "Проверка неполная или с ошибкой", emphasis: true)
                }
            }
            Spacer(minLength: 4)
            Image(systemName: "chevron.right").font(.caption.weight(.semibold))
                .foregroundStyle(CourtDesign.muted).accessibilityHidden(true)
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .frame(minHeight: 44)
        .contentShape(Rectangle())
        .accessibilityElement(children: .combine)
    }
}

struct AddCaseSheet: View {
    @EnvironmentObject var store: Store
    @Environment(\.dismiss) var dismiss
    @State private var url = ""
    @State private var client = ""

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Ссылка на карточку дела (sudrf.ru, mos-gorsud.ru)", text: $url, axis: .vertical)
                        .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                    TextField("Доверитель", text: $client)
                }
                Section {
                    Text("Дело добавит и загрузит с сайта суда программа на компьютере при ближайшей синхронизации; результат появится в «Журнале».")
                        .font(.footnote).foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Новое дело")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Отмена") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Добавить") {
                        store.command("add_case", args: ["url": url.trimmingCharacters(in: .whitespacesAndNewlines), "client": client])
                        dismiss()
                    }.disabled(!url.lowercased().hasPrefix("http"))
                }
            }
        }
    }
}
