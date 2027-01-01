#if COURTMON_PERSONAL_MOBILE
import CourtCore
import SwiftUI

// UI-only spoken summary. Include the date even in calendar rows whose
// visual date is provided by a section heading. Never infer a court timezone.
enum PersonalCaseSpokenSummary {
    static func text(_ record:PersonalReaderCase,reference:Date) -> String {
        func trimmed(_ value:String) -> String {
            value.trimmingCharacters(in:.whitespacesAndNewlines)
        }
        let number=trimmed(record.number)
        let court=trimmed(record.court_name)
        let instance=trimmed(record.instance)
        let rawHearing=trimmed(record.next_hearing)
        var parts=[
            (number.isEmpty || number == "№") ? "Номер дела не указан" : "Номер дела: "+number,
            court.isEmpty ? "Суд не указан" : "Суд: "+court
        ]
        if !instance.isEmpty { parts.append("Инстанция: "+instance) }
        if rawHearing.isEmpty {
            parts.append("Дата следующего заседания в снимке не указана")
        } else if let hearing=PersonalHearingDate.parse(rawHearing) {
            let prefix=PersonalAgenda.dayRelation(hearing.date,relativeTo:reference) == .past ?
                "Прошедшая дата в снимке: " : "Дата заседания в снимке: "
            parts.append(prefix+PersonalAgenda.dateText(hearing.date))
            if hearing.hasKnownTime {
                parts.append("Время: "+PersonalAgenda.timeText(hearing.date)+", время из снимка, часовой пояс не указан")
            } else {
                parts.append("Время не указано")
            }
        } else {
            parts.append("Дата заседания в снимке не распознана")
        }
        return parts.joined(separator:". ")
    }
}

/// Pure strings consumed directly by the visual row. No session or data access.
struct PersonalCaseRowDisplay {
    let number:String
    let court:String
    let instance:String?
    let hearingMissing:Bool

    init(_ record:PersonalReaderCase) {
        let rawNumber=record.number.trimmingCharacters(in:.whitespacesAndNewlines)
        // A supplied presentation designator must not be added a second time.
        let number=rawNumber.hasPrefix("№") ? String(rawNumber.dropFirst()).trimmingCharacters(in:.whitespacesAndNewlines) : rawNumber
        let court=record.court_name.trimmingCharacters(in:.whitespacesAndNewlines)
        let instance=record.instance.trimmingCharacters(in:.whitespacesAndNewlines)
        self.number="№ "+(number.isEmpty ? "не указан" : number)
        self.court=court.isEmpty ? "Суд не указан" : court
        self.instance=instance.isEmpty ? nil : instance
        self.hearingMissing=record.next_hearing.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty
    }
}

/// Presentational row over an already supplied DTO. The caller retains access checks.
@MainActor
struct PersonalCasePresentationRow: View {
    let c:PersonalReaderCase
    let agenda:Bool
    let reference:Date

    var body: some View {
        let display=PersonalCaseRowDisplay(c)
        return VStack(alignment:.leading,spacing:5) {
            Text(display.number).font(.headline).foregroundStyle(CourtDesign.text)
                .fixedSize(horizontal:false,vertical:true)
            Text(display.court)
                .font(.subheadline).foregroundStyle(CourtDesign.muted)
                .fixedSize(horizontal:false,vertical:true)
            if let instance=display.instance {
                Text(instance).font(.caption).foregroundStyle(CourtDesign.muted)
                    .fixedSize(horizontal:false,vertical:true)
            }
            if let hearing=PersonalHearingDate.parse(c.next_hearing) {
                let d=hearing.date
                let known=hearing.hasKnownTime
                let past=PersonalAgenda.dayRelation(d,relativeTo:reference) == .past
                let label=PersonalAgenda.dateText(d)+(known ? " "+PersonalAgenda.timeText(d)+" · время из снимка, часовой пояс не указан" : " · время не указано")
                if agenda {
                    CourtStatusLabel(icon:"clock",title:known ? PersonalAgenda.timeText(d)+" · время из снимка, часовой пояс не указан" : "Время не указано",emphasis:known)
                } else {
                    CourtStatusLabel(icon:"calendar",title:(past ? "Прошедшая дата в снимке: " : "")+label,emphasis:!past)
                }
            } else {
                CourtStatusLabel(icon:"calendar",title:display.hearingMissing ?
                    "Дата следующего заседания в снимке не указана" : "Дата заседания в снимке не распознана",emphasis:!display.hearingMissing)
            }
        }.padding(.horizontal,16).padding(.vertical,12)
            .frame(maxWidth:.infinity,alignment:.leading).background(CourtDesign.surface)
            .accessibilityElement(children:.ignore)
            .accessibilityLabel(Text(PersonalCaseSpokenSummary.text(c,reference:reference)))
    }
}
#endif
