#if os(iOS)
import CourtCore
import CourtPublicMonitor
import SwiftUI

@MainActor
private final class LocalRegistryController:ObservableObject {
    struct Proposal {
        let url:String
        let observation:PublicObservation
    }
    @Published private(set) var state:LocalRegistryState?
    @Published private(set) var busy=false
    @Published private(set) var checkingURL:String?
    @Published private(set) var proposed:Proposal?
    @Published private(set) var message:String?
    private let store=LocalProtectedRegistryStore.shared
    private let monitor=PublicManualMonitor()
    private var checkTask:Task<Void,Never>?

    var available:Bool { state != nil && !busy && checkingURL==nil }

    func load() async {
        guard state==nil,!busy else { return }
        busy=true
        defer { busy=false }
        do { state=try await store.load(); message=nil }
        catch { message="Защищённый реестр недоступен. Повторите после разблокировки устройства. Существующие данные не перезаписаны." }
    }

    @discardableResult
    private func change(_ operation:(inout LocalRegistryState)throws->String?) async -> Bool {
        guard available,let previous=state else { return false }
        var next=previous
        busy=true
        defer { busy=false }
        do {
            let notice=try operation(&next)
            try await store.save(next,replacing:previous)
            state=next; message=notice
            return true
        } catch {
            message="Не удалось сохранить защищённый реестр. Предыдущие данные сохранены."
            return false
        }
    }

    func setEnabled(_ enabled:Bool) async {
        if !enabled { proposed=nil }
        await change { next in
            next.setManualEnabled(enabled)
            return enabled ? "Ручная проверка разрешена. Фоновая проверка выключена." : "Ручные проверки отключены."
        }
    }

    func add(_ text:String) async -> Bool {
        await change { next in
            let result=next.importManual(text)
            guard !result.tooLarge else { throw LocalRegistryError.tooLarge }
            return "Добавлено: \(result.added). Повторы: \(result.duplicates). Отклонено: \(result.rejected)."
        }
    }

    func remove(_ url:String) async {
        if proposed?.url==url { proposed=nil }
        await change { next in next.remove(url); return "Ссылка удалена из локального реестра." }
    }

    func dismissProposal() { proposed=nil }

    func confirm() async {
        guard let value=proposed else { return }
        let saved=await change { next in
            try next.confirm(value.observation,for:value.url)
            return "Карточка подтверждена. Доступна ручная проверка."
        }
        if saved { proposed=nil }
    }

    func cancelCheck() {
        checkTask?.cancel()
        proposed=nil
    }

    func beginCheck(_ url:String) {
        guard available,let current=state,current.manualEnabled,
              let entry=current.entries.first(where:{ $0.url==url }) else { return }
        proposed=nil
        checkingURL=url
        message="Проверяем выбранную публичную карточку."
        checkTask=Task { [weak self] in
            guard let self=self else { return }
            defer { self.checkingURL=nil; self.checkTask=nil }
            let result=await self.monitor.check(url:entry.url,enabled:current.manualEnabled,
                                                expected:entry.identity,previous:entry.lastGood)
            guard !Task.isCancelled else { self.message="Проверка отменена."; return }
            if result.status == .needsConfirmation,let proposal=result.proposal {
                self.proposed=Proposal(url:entry.url,observation:proposal)
                self.message="Сверьте номер дела и суд перед подтверждением."
                return
            }
            if result.status == .verified || result.status == .unchanged {
                guard let previous=self.state,previous.manualEnabled,
                      previous.entries.contains(where:{ $0==entry }) else { return }
                var next=previous
                do {
                    try next.apply(result,for:entry.url)
                    // Once a successful result is accepted, atomic persistence
                    // is allowed to finish even if the scene becomes inactive.
                    try await self.store.save(next,replacing:previous)
                    self.state=next
                    self.message=result.status == .unchanged ? "Новых изменений не найдено." : "Получены проверенные сведения."
                } catch {
                    self.message="Не удалось сохранить новые сведения; прежняя карточка сохранена."
                }
            } else {
                self.message=self.statusText(result.status)
            }
        }
    }

    private func statusText(_ status:PublicCheckStatus)->String {
        switch status {
        case .unsupported: return "Самостоятельная проверка этого источника пока не поддерживается. Можно открыть официальный сайт вручную."
        case .manualRequired: return "Сайт требует ручной проверки доступа. Автоматических повторов не будет."
        case .unavailable: return "Сайт временно недоступен. Ранее полученные сведения сохранены."
        case .identityMismatch: return "Карточка не совпала с подтверждённым делом. Сведения не изменены."
        case .partial: return "Получены неполные сведения. Прежняя карточка не изменена."
        case .cancelled: return "Проверка отменена."
        case .cooldown: return "Подождите немного перед следующей проверкой."
        case .needsConfirmation: return "Сначала подтвердите сведения о деле."
        case .verified,.unchanged: return "Проверка завершена."
        }
    }
}

/// Standalone local UI candidate. Not a production target and not shown in
/// commercial/legacy app; no license bypass or PC/relay dependency.
@MainActor
public struct CourtLocalRegistryView:View {
    @StateObject private var model=LocalRegistryController()
    @State private var draft=""
    @State private var removing:String?
    @State private var removalDialog=false
    @Environment(\.scenePhase) private var phase

    public init() {}

    private let canvas=Color(red:246/255.0,green:247/255.0,blue:250/255.0)
    private let accent=Color(red:91/255.0,green:57/255.0,blue:128/255.0)

    private func typeLabel(_ raw:String)->String {
        switch raw {
        case "hearing": return "Заседание"
        case "preliminary": return "Предварительное заседание"
        case "conversation": return "Беседа"
        case "interview": return "Собеседование"
        case "preparation": return "Подготовка дела"
        default: return "Тип события не определён"
        }
    }

    private func label(_ title:String,_ value:String)->some View {
        VStack(alignment:.leading,spacing:3) {
            Text(title).font(.caption).foregroundStyle(.secondary)
            Text(value).font(.body).fixedSize(horizontal:false,vertical:true)
        }.accessibilityElement(children:.combine)
    }

    @ViewBuilder
    private func observation(_ value:PublicObservation)->some View {
        label("Номер дела",value.identity.number)
        label("Суд",value.identity.court)
        if let uid=value.identity.uid { label("УИД",uid) }
        if !value.status.isEmpty { label("Состояние",value.status) }
        if !value.result.isEmpty { label("Результат",value.result) }
        label("Истец / Ответчик","Не подтверждены источником")
        ForEach(Array(value.hearings.enumerated()),id:\.offset) { _,event in
            VStack(alignment:.leading,spacing:4) {
                Text(typeLabel(event.eventType)).font(.headline)
                if !event.stage.isEmpty && event.stage != typeLabel(event.eventType) {
                    Text(event.stage).font(.caption).foregroundStyle(.secondary)
                }
                label("Дата",event.date)
                label("Время",event.time ?? "Не указано")
                label("Зал",event.room.isEmpty ? "Не указан" : event.room)
                if !event.result.isEmpty { label("Результат",event.result) }
            }.padding(.vertical,6)
        }
        Text("Последняя подтверждённая проверка: "+Date(timeIntervalSince1970:TimeInterval(value.checkedAt)).formatted())
            .font(.caption).foregroundStyle(.secondary)
    }

    @ViewBuilder
    private func entry(_ value:LocalRegistryEntry,enabled:Bool)->some View {
        VStack(alignment:.leading,spacing:8) {
            if let last=value.lastGood {
                observation(last)
            } else {
                Text("Дело ещё не подтверждено").font(.headline)
                Text("Проверьте публичную карточку и подтвердите номер дела.").font(.caption).foregroundStyle(.secondary)
            }
            Text(value.url).font(.caption).foregroundStyle(.secondary).textSelection(.disabled)
            if PublicCaseLink.canonical(value.url)==value.url,let destination=URL(string:value.url) {
                Link(destination:destination) {
                    Label("Открыть официальный сайт",systemImage:"safari").frame(minHeight:44)
                }.buttonStyle(.borderless)
                    .disabled(!model.available || phase != .active)
            }
            if MosgorsudPublicParser.canonical(value.url) != nil {
                Button {
                    model.beginCheck(value.url)
                } label: {
                    Label(model.checkingURL==value.url ? "Проверяем" : "Проверить вручную",systemImage:"arrow.clockwise")
                        .frame(minHeight:44)
                }.buttonStyle(.bordered)
                    .disabled(!enabled || !model.available || phase != .active)
            } else {
                Text("Ручная проверка приложением пока недоступна для этого источника.").font(.caption).foregroundStyle(.secondary)
            }
            Button(role:.destructive) { removing=value.url; removalDialog=true } label: {
                Label("Удалить из локального реестра",systemImage:"trash").frame(minHeight:44)
            }.buttonStyle(.borderless)
                .disabled(!model.available || phase != .active)
        }
        // List's automatic action style is row-dependent. Keep the three
        // controls individually styled rather than one row-wide action.
        .buttonStyle(.borderless)
        .padding(.vertical,6)
    }

    public var body:some View {
        NavigationStack {
            List {
                if let state=model.state {
                    Section("Ручная проверка") {
                        Toggle("Разрешить проверки на этом устройстве",isOn:Binding(
                            get:{ state.manualEnabled },
                            set:{ value in Task { await model.setEnabled(value) } }
                        )).disabled(!model.available)
                        Text("Проверки запускаются только вами. Фоновая проверка выключена.").font(.caption).foregroundStyle(.secondary)
                        if model.checkingURL != nil {
                            Button("Отменить текущую проверку") { model.cancelCheck() }.frame(minHeight:44)
                        }
                    }
                    Section("Добавить официальные ссылки") {
                        TextField("Одна ссылка в строке",text:$draft,axis:.vertical)
                            .lineLimit(2...5).textInputAutocapitalization(.never).autocorrectionDisabled().privacySensitive()
                        Button {
                            let input=draft
                            Task {
                                if await model.add(input),draft==input { draft="" }
                            }
                        } label: {
                            Label("Добавить",systemImage:"plus").frame(minHeight:44)
                        }.disabled(!model.available || draft.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty)
                        Text("Добавление ссылок не отправляет запросы в суд.").font(.caption).foregroundStyle(.secondary)
                    }
                    if let proposal=model.proposed {
                        Section("Подтвердить карточку суда") {
                            observation(proposal.observation)
                            Button("Подтвердить это дело") { Task { await model.confirm() } }
                                .frame(minHeight:44).disabled(!model.available)
                            Button("Отмена",role:.cancel) { model.dismissProposal() }.frame(minHeight:44)
                        }
                    }
                    Section("Локальные дела · \(state.entries.count)") {
                        if state.entries.isEmpty {
                            Text("Вставьте ссылку на официальную карточку суда.").foregroundStyle(.secondary)
                        }
                        ForEach(state.entries) { value in entry(value,enabled:state.manualEnabled) }
                    }
                } else if model.busy {
                    ProgressView("Открываем защищённый реестр")
                } else {
                    Button("Повторить открытие") { Task { await model.load() } }.frame(minHeight:44)
                }
                if let message=model.message {
                    Section("Статус") { Text(message).font(.footnote) }
                }
            }
            .scrollContentBackground(.hidden).background(canvas)
            .navigationTitle("Локальный реестр")
            .task { await model.load() }
            .confirmationDialog("Удалить ссылку и сохранённую карточку?",isPresented:$removalDialog,
                                titleVisibility:.visible,presenting:removing) { url in
                Button("Удалить",role:.destructive) {
                    removing=nil
                    Task { await model.remove(url) }
                }
                Button("Отмена",role:.cancel) { removing=nil }
            }
        }
        .tint(accent).preferredColorScheme(.light).privacySensitive()
        .overlay {
            if phase != .active {
                ZStack {
                    Color(red:37/255.0,green:42/255.0,blue:52/255.0).ignoresSafeArea()
                    Label("Личные сведения скрыты",systemImage:"lock.shield").foregroundStyle(.white)
                }
            }
        }
        .onChange(of:phase) { value in
            if value != .active { draft=""; removing=nil; removalDialog=false; model.cancelCheck() }
        }
        .onDisappear { draft=""; removing=nil; removalDialog=false; model.cancelCheck() }
    }
}
#endif
