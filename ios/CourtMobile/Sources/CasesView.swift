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

    var body: some View {
        NavigationStack {
            List {
                StatusBanner()
                Picker("", selection: $scope) {
                    Text("В работе").tag(0); Text("Все").tag(1); Text("Архив").tag(2)
                }
                .pickerStyle(.segmented)
                ForEach(sections, id: \.0) { title, items in
                    Section(title) {
                        ForEach(items) { c in
                            NavigationLink(value: c.id) { CaseRow(c: c) }
                        }
                    }
                }
            }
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
        VStack(alignment: .leading, spacing: 3) {
            HStack {
                Text("№ \(c.shortNumber)").font(.headline)
                Spacer()
                if (c.plan ?? []).contains(where: { $0.done != true }) {
                    Image(systemName: "checklist").foregroundStyle(.blue)
                }
                if let w = c.writ?.state, w == "delayed" || w == "need_request" {
                    Image(systemName: "doc.badge.clock").foregroundStyle(w == "delayed" ? Color.red : Color.orange)
                }
                if c.check_status == "error" || c.check_status == "partial" {
                    Image(systemName: "exclamationmark.triangle").foregroundStyle(.orange)
                }
            }
            Text(c.court ?? "").font(.subheadline).foregroundStyle(.secondary).lineLimit(1)
            if let d = c.hearingDate {
                Text("Заседание: \(DateParse.ru(d))").font(.subheadline)
                    .foregroundStyle(d < Date().addingTimeInterval(3 * 86400) ? Color.red : Color.primary)
            } else if let st = c.state {
                Text(st).font(.caption).foregroundStyle(.secondary)
            }
        }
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
