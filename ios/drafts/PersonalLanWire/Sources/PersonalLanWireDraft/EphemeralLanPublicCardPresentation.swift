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
    // Snapshot formation is not a court-source observation timestamp.
    public let snapshotGeneratedUTC:String
    public let sourceNote:String
    public let officialURL:URL?
    // Same typed civil date/time used by the local calendar projection.
    let civilDay:String?
    let knownClock:String?
    public var description:String { "EphemeralLanPublicCardPresentation(redacted)" }
    public var debugDescription:String { description }

    init(record:EphemeralLanCase,detailsAllowed:Bool,snapshotGenerated:Int64?=nil) {
        snapshotGeneratedUTC=Self.snapshotTime(snapshotGenerated)
        sourceNote="Снимок данных с компьютера. Дата проверки сайта суда не передана; время формирования снимка не подтверждает актуальность судебных сведений."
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
                civilDay=date
                knownClock=detail.hearingTime
                hearingDate=parts.count==3 ? "\(parts[2]).\(parts[1]).\(parts[0])" : missingDate
                hearingTime=detail.hearingTime ?? missingTime
            } else {
                civilDay=nil
                knownClock=nil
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
                let c=CourtPublicHearingCalendar.calendar.dateComponents([.year,.month,.day],from:summary.date)
                civilDay=String(format:"%04d-%02d-%02d",c.year ?? 0,c.month ?? 0,c.day ?? 0)
                let time=CourtPublicHearingCalendar.timeText(summary.date)
                // The legacy scalar midnight may be a date-only sentinel.
                // Only v5 evidence can give explicit real midnight.
                let known=summary.hasKnownTime && time != "00:00" ? time : nil
                knownClock=known
                hearingTime=known ?? missingTime
            } else {
                civilDay=nil
                knownClock=nil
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

    private static func snapshotTime(_ stamp:Int64?)->String {
        // Display only authenticated snapshot metadata, never checkedAt (access
        // check) or the local clock as a substitute for a court-source check.
        guard let stamp=stamp,stamp>0,stamp<=253370764799 else {
            return "Время формирования не передано"
        }
        let format=DateFormatter()
        format.locale=Locale(identifier:"en_US_POSIX")
        format.calendar=Calendar(identifier:.gregorian)
        format.timeZone=TimeZone(secondsFromGMT:0)!
        format.dateFormat="dd.MM.yyyy HH:mm:ss 'UTC'"
        return format.string(from:Date(timeIntervalSince1970:TimeInterval(stamp)))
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

/// One displayed hearing summary from a current leased snapshot row.
/// Do not cache, serialize, log or use this as a system-calendar appointment.
/// The wire has no complete multi-hearing/dispute list or timezone.
struct EphemeralLanCalendarEntry: CustomStringConvertible, CustomDebugStringConvertible {
    let snapshotIndex:Int
    let day:String
    let clock:String?
    let number:String
    let court:String
    let instance:String
    let eventType:String
    let room:String
    var description:String { "EphemeralLanCalendarEntry(redacted)" }
    var debugDescription:String { description }

    fileprivate init(index:Int,day:String,card:EphemeralLanPublicCardPresentation) {
        snapshotIndex=index;self.day=day;clock=card.knownClock
        number=card.number;court=card.court;instance=card.instance
        eventType=card.eventType;room=card.room
    }
}

struct EphemeralLanCalendarDay: CustomStringConvertible, CustomDebugStringConvertible {
    let day:String
    let entries:[EphemeralLanCalendarEntry]
    var description:String { "EphemeralLanCalendarDay(redacted)" }
    var debugDescription:String { description }
}

struct EphemeralLanCalendarPresentation: CustomStringConvertible, CustomDebugStringConvertible {
    let days:[EphemeralLanCalendarDay]
    let undatedCount:Int
    let note="По переданной сводке — не полный список мероприятий; время местное, часовой пояс не указан."
    var description:String { "EphemeralLanCalendarPresentation(redacted)" }
    var debugDescription:String { description }

    // Only the session lease path may supply authenticated snapshot records.
    // The range has already been validated as canonical civil dates.
    init(records:[EphemeralLanCase],detailsAllowed:Bool,fromDay:String,throughDay:String) {
        var entries=[EphemeralLanCalendarEntry]()
        var undated=0
        for (index,record) in records.enumerated() {
            let card=EphemeralLanPublicCardPresentation(record:record,detailsAllowed:detailsAllowed)
            guard let day=card.civilDay,day >= "1900-01-01",day <= "9998-12-31" else {
                undated+=1
                continue
            }
            guard day >= fromDay,day <= throughDay else { continue }
            entries.append(EphemeralLanCalendarEntry(index:index,day:day,card:card))
        }
        // Known clock first, then date-only; stable row order within an equal
        // appointment. Never merge same case number/date or invent IDs.
        entries.sort { a,b in
            if a.day != b.day { return a.day < b.day }
            switch (a.clock,b.clock) {
            case let (left?,right?) where left != right: return left < right
            case (_?,nil): return true
            case (nil,_?): return false
            default: return a.snapshotIndex < b.snapshotIndex
            }
        }
        var result=[EphemeralLanCalendarDay]()
        var current=[EphemeralLanCalendarEntry]()
        var day:String?=nil
        for entry in entries {
            if let previous=day,previous != entry.day {
                result.append(EphemeralLanCalendarDay(day:previous,entries:current))
                current=[]
            }
            day=entry.day
            current.append(entry)
        }
        if let day=day { result.append(EphemeralLanCalendarDay(day:day,entries:current)) }
        self.days=result;undatedCount=undated
    }
}

enum EphemeralLanCalendarError:Error,Equatable { case invalidRange }
