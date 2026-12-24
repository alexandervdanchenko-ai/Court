import CourtPublicCore
import Foundation

/// A display-only view model for the scoped personal wire draft. No Codable,
/// persistence, requests, navigation, external links opening or active UI.
public struct EphemeralLanPublicCardPresentation: CustomStringConvertible, CustomDebugStringConvertible {
    public let number:String
    public let court:String
    public let instance:String
    public let eventType:String
    public let hearingDate:String
    public let hearingTime:String
    public let room:String
    public let plaintiffs:[String]
    public let defendants:[String]
    public let plaintiffsPlaceholder:String
    public let defendantsPlaceholder:String
    public let participantsNote:String
    public let scheduleNote:String
    public let officialURL:URL?
    public var description:String { "EphemeralLanPublicCardPresentation(redacted)" }
    public var debugDescription:String { description }

    init(record:EphemeralLanCase,detailsAllowed:Bool) {
        number=Self.visible(record.number,missing:"Номер дела не указан")
        court=Self.visible(record.courtName,missing:"Суд не указан")
        instance=Self.visible(record.instance,missing:"Инстанция не указана")
        if let ref=record.caseRef,PublicCaseLink.validRef(ref),
           let url=record.publicURL,PublicCaseLink.canonical(url)==url {
            officialURL=URL(string:url)
        } else {
            officialURL=nil
        }
        let missingKind="Вид мероприятия не указан"
        let missingDate="Дата не указана"
        let missingTime="Время не указано"
        let missingRoom="Зал не указан"
        if detailsAllowed,let detail=record.details {
            let types=["hearing":"Заседание",
                       "preliminary":"Предварительное заседание",
                       "conversation":"Беседа",
                       "interview":"Собеседование",
                       "preparation":"Подготовка дела"]
            eventType=types[detail.hearingType] ?? missingKind
            if let date=detail.hearingDate {
                let parts=date.split(separator:"-")
                hearingDate=parts.count==3 ? "\(parts[2]).\(parts[1]).\(parts[0])" : missingDate
                hearingTime=detail.hearingTime ?? missingTime
            } else {
                hearingDate=missingDate
                hearingTime=missingTime
            }
            room=Self.visible(detail.room,missing:missingRoom)
            plaintiffs=detail.plaintiffs
            defendants=detail.defendants
            plaintiffsPlaceholder=Self.emptyListText(complete:detail.participantsComplete)
            defendantsPlaceholder=Self.emptyListText(complete:detail.participantsComplete)
            let p=Self.count(" Истцы",shown:detail.plaintiffs.count,total:detail.plaintiffTotal)
            let d=Self.count(" Ответчики",shown:detail.defendants.count,total:detail.defendantTotal)
            participantsNote=(detail.participantsComplete ? "Список по опубликованным сведениям." :
                "Передан неполный список; уточните на сайте суда.")+p+d
            scheduleNote=detail.hearingTime != nil && detail.hearingDate != nil ? "Время указано судом; часовой пояс не указан." : "Не все реквизиты мероприятия опубликованы."
        } else {
            eventType=missingKind
            room=missingRoom
            if let summary=CourtPublicHearingDate.parse(record.nextHearing) {
                hearingDate=CourtPublicHearingCalendar.dateText(summary.date)
                let time=CourtPublicHearingCalendar.timeText(summary.date)
                // The legacy scalar midnight may be a date-only sentinel.
                // Only v5 evidence can give explicit real midnight.
                hearingTime=summary.hasKnownTime && time != "00:00" ? time : missingTime
            } else {
                hearingDate=missingDate
                hearingTime=missingTime
            }
            plaintiffs=[]; defendants=[]
            plaintiffsPlaceholder="Сведения не переданы"
            defendantsPlaceholder="Сведения не переданы"
            participantsNote="Подробные опубликованные сведения об участниках не переданы."
            scheduleNote="Дата и время по сводке; полные реквизиты не переданы, часовой пояс не указан."
        }
    }

    private static func visible(_ value:String,missing:String)->String {
        let v=value.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !v.isEmpty,v.unicodeScalars.count<=512,!v.unicodeScalars.contains(where: {
            let n=$0.value
            return n<32 || n==127 || (0x202a...0x202e).contains(n) || (0x2066...0x2069).contains(n)
        }) else { return missing }
        return v
    }

    private static func emptyListText(complete:Bool)->String {
        complete ? "Не перечислены в опубликованных сведениях" : "Нет полной информации"
    }

    private static func count(_ label:String,shown:Int,total:Int?)->String {
        if let total=total { return "\(label): \(shown) из \(total)." }
        return "\(label): \(shown) передано."
    }
}
