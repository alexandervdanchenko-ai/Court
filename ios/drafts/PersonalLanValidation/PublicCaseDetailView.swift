import SwiftUI
import PersonalLanWireDraft

/// Read-only renderer of an already checked, current foreground presentation.
/// The caller must re-resolve the lease on every display/action; do not retain
/// a card in navigation state, cache, tasks, history or logs. No source fetch.
struct PublicCaseDetailView: View {
    @Environment(\.scenePhase) private var phase
    private let presentation:EphemeralLanPublicCardPresentation?

    init(presentation:EphemeralLanPublicCardPresentation?) {
        self.presentation=presentation
    }

    var body: some View {
        Group {
            if phase == .active,let card=presentation {
                PublicCardContent(fields:PublicCardFields(card))
            } else {
                VStack(spacing:8) {
                    Image(systemName:"lock.shield")
                    Text("Карточка недоступна").font(.headline)
                    Text("Повторно проверьте доступ и актуальность сведений.")
                        .font(.subheadline).foregroundStyle(.secondary)
                }.padding(24)
            }
        }
        .privacySensitive()
    }
}

// Validation-only fixture: cannot be passed to PublicCaseDetailView. No
// credentials, case data from a service, session, or executable link.
struct SyntheticPublicCardPreview: View {
    var body: some View {
        VStack(alignment:.leading,spacing:4) {
            Text("Учебный пример · не реальные судебные сведения")
                .font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            PublicCardContent(fields:.synthetic)
        }
    }
}

private struct PublicCardFields {
    let number:String
    let court:String
    let instance:String
    let eventType:String
    let hearingDate:String
    let hearingTime:String
    let room:String
    let plaintiffs:[String]
    let defendants:[String]
    let plaintiffsPlaceholder:String
    let defendantsPlaceholder:String
    let participantsNote:String
    let scheduleNote:String
    let snapshotGeneratedUTC:String
    let sourceNote:String
    let officialURL:String?
}

private extension PublicCardFields {
    init(_ card:EphemeralLanPublicCardPresentation) {
        self.init(number:card.number,court:card.court,instance:card.instance,
                  eventType:card.eventType,hearingDate:card.hearingDate,hearingTime:card.hearingTime,
                  room:card.room,plaintiffs:card.plaintiffs,defendants:card.defendants,
                  plaintiffsPlaceholder:card.plaintiffsPlaceholder,defendantsPlaceholder:card.defendantsPlaceholder,
                  participantsNote:card.participantsNote,scheduleNote:card.scheduleNote,
                  snapshotGeneratedUTC:card.snapshotGeneratedUTC,sourceNote:card.sourceNote,
                  officialURL:card.officialURL?.absoluteString)
    }

    static let synthetic=PublicCardFields(
        number:"УЧЕБНОЕ-0001/2027",court:"Учебный суд (пример)",instance:"Первая инстанция",
        eventType:"Предварительное заседание",hearingDate:"21.01.2027",hearingTime:"10:30",room:"Условный зал 5",
        plaintiffs:["Учебный истец 1","Учебный истец 2"],defendants:["Учебный ответчик"],
        plaintiffsPlaceholder:"Не перечислены",defendantsPlaceholder:"Не перечислены",
        participantsNote:"Учебные данные: передано 2 истца и 1 ответчик.",
        scheduleNote:"Учебное время; часовой пояс не указан.",
        snapshotGeneratedUTC:"15.01.2027 07:59:57 UTC",sourceNote:"Учебный снимок; не подтверждение проверки сайта суда.",
        officialURL:"https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"
    )
}

private struct PublicCardContent: View {
    let fields:PublicCardFields

    var body: some View {
        ScrollView {
            LazyVStack(alignment:.leading,spacing:12) {
                section("Дело",symbol:"folder") {
                    Text(verbatim:fields.number).font(.title2.weight(.semibold))
                        .fixedSize(horizontal:false,vertical:true)
                    field("Суд",fields.court)
                    field("Инстанция",fields.instance)
                }
                section("Судебное мероприятие",symbol:"calendar") {
                    Text(verbatim:fields.eventType).font(.headline)
                        .fixedSize(horizontal:false,vertical:true)
                    field("Дата",fields.hearingDate)
                    field("Время",fields.hearingTime)
                    field("Зал / кабинет",fields.room)
                    note(fields.scheduleNote)
                }
                section("Участники",symbol:"person.2") {
                    people("Истцы",fields.plaintiffs,placeholder:fields.plaintiffsPlaceholder)
                    Divider()
                    people("Ответчики",fields.defendants,placeholder:fields.defendantsPlaceholder)
                    note(fields.participantsNote)
                }
                section("Источник и актуальность",symbol:"clock") {
                    field("Сформирован снимок",fields.snapshotGeneratedUTC)
                    note(fields.sourceNote)
                }
                section("Официальная карточка",symbol:"doc.text.magnifyingglass") {
                    // Render verbatim, not a markdown/interactive hyperlink.
                    field("Адрес сайта суда",fields.officialURL ?? "Ссылка не передана")
                    if fields.officialURL != nil {
                        note("Переход по ссылке пока отключён в проверочном интерфейсе.")
                    }
                }
            }.padding(.vertical,8).padding(.horizontal,2)
        }
        .background(Color(uiColor:.systemGroupedBackground))
    }

    private func section<Content:View>(_ title:String,symbol:String,
                                        @ViewBuilder content:()->Content) -> some View {
        VStack(alignment:.leading,spacing:9) {
            Label(title,systemImage:symbol)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(.secondary)
                .accessibilityAddTraits(.isHeader)
            content()
        }
        .frame(maxWidth:.infinity,alignment:.leading)
        .padding(14)
        .background(Color(uiColor:.secondarySystemGroupedBackground),in:RoundedRectangle(cornerRadius:18,style:.continuous))
        .accessibilityElement(children:.contain)
    }

    private func field(_ label:String,_ value:String) -> some View {
        VStack(alignment:.leading,spacing:2) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            Text(verbatim:value).font(.body).fixedSize(horizontal:false,vertical:true)
        }.frame(maxWidth:.infinity,alignment:.leading)
            .accessibilityElement(children:.combine)
    }

    private func people(_ label:String,_ names:[String],placeholder:String) -> some View {
        VStack(alignment:.leading,spacing:5) {
            Text(label).font(.caption.weight(.semibold)).foregroundStyle(.secondary)
            if names.isEmpty {
                Text(verbatim:placeholder).font(.body).fixedSize(horizontal:false,vertical:true)
            } else {
                ForEach(names.indices,id:\.self) { index in
                    Text(verbatim:names[index]).font(.body).fixedSize(horizontal:false,vertical:true)
                }
            }
        }
    }

    private func note(_ text:String) -> some View {
        Text(verbatim:text).font(.caption).foregroundStyle(.secondary)
            .fixedSize(horizontal:false,vertical:true)
    }
}
