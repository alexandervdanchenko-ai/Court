import SwiftUI
import CourtPublicCore

/// Compile-only reusable local draft. Not activated by ValidationApp.
/// Never receives a PC snapshot, makes a source request, opens a URL, or
/// persists any data; the visible list is in-memory and independent of sync.
struct LocalManualLinksView: View {
    @Environment(\.scenePhase) private var phase
    @State private var input=""
    @State private var flow=LocalManualLinkListFlow()

    var body: some View {
        Group {
            if phase == .active {
                List {
                    Section {
                        Text("Локальный список ссылок")
                            .font(.headline)
                        Text("Ссылки только добавлены на телефоне. Сайт суда не проверялся, синхронизации с компьютером нет.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    if let preview=flow.pending {
                        Section("Проверка формата адресов") {
                            if preview.report.tooLarge {
                                Text("Слишком большой объём. Вставьте ссылки несколькими порциями.")
                            } else {
                                Text("К добавлению: \(preview.report.added) · Повторы: \(preview.report.duplicates) · Отклонено: \(preview.report.rejected)")
                                    .font(.subheadline)
                                ForEach(preview.additions,id:\.self) { link in
                                    Text(verbatim:link).font(.footnote)
                                        .fixedSize(horizontal:false,vertical:true)
                                }
                                Button("Добавить допустимые адреса") {
                                    _=flow.confirm()
                                }.disabled(preview.additions.isEmpty)
                            }
                            Button("Отмена",role:.cancel) { clearDraft() }
                        }
                    } else {
                        Section("Добавить дела") {
                            Text("Вставьте официальный адрес карточки. Несколько адресов — по одному на строку.")
                                .font(.caption).foregroundStyle(.secondary)
                            TextEditor(text:$input)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled(true)
                                .frame(minHeight:88)
                                .accessibilityLabel("Адреса карточек дел")
                            Button("Проверить формат") {
                                flow.prepare(input)
                                input=""
                            }.disabled(input.isEmpty)
                        }
                    }
                    Section("Добавлено: \(flow.links.count)") {
                        if flow.links.isEmpty {
                            Text("Локальный список пуст.").foregroundStyle(.secondary)
                        }
                        ForEach(flow.links,id:\.self) { link in
                            Text(verbatim:link).font(.footnote)
                                .fixedSize(horizontal:false,vertical:true)
                        }
                    }
                }
            } else {
                Text("Локальный список скрыт.")
            }
        }
        .privacySensitive()
        .onChange(of:phase) { next in
            if next != .active { clearDraft() }
        }
        .onDisappear { clearDraft() }
    }

    private func clearDraft() {
        input=""
        flow.cancel()
    }
}
