// PRIVATE TEST-ONLY SOURCE FIXTURE. Do not include in production target.
// Exact reviewed row, picker, adaptive heading and spoken-summary slices below.
// Only the agenda reference is fixed by this fixture for deterministic synthetic dates.
// No PersonalMobileReader, account, credential, network, server, production flags or real cases.
import Foundation
import SwiftUI
import UIKit

public struct PersonalReaderCase: Codable, Equatable {
    public let number: String
    public let court_name: String
    public let instance: String
    public let next_hearing: String
}
/// V3 hearing times are court-local wall-clock values; the protocol does not
/// carry a court timezone. `date` is a synthetic sortable representation,
/// not a converted instant or a time to pass to a system calendar.
public struct PersonalHearingDate {
    public let date:Date
    public let hasKnownTime:Bool

    private static let iso = try! NSRegularExpression(
        pattern:#"^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:[ T]([0-9]{1,2}):([0-9]{2})(?::([0-9]{2}))?)?$"#)
    private static let russian = try! NSRegularExpression(
        pattern:#"^([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4})(?: ([0-9]{1,2}):([0-9]{2})(?::([0-9]{2}))?)?$"#)

    public static func parse(_ raw:String) -> PersonalHearingDate? {
        let value=raw.trimmingCharacters(in:.whitespacesAndNewlines)
        let range=NSRange(value.startIndex..<value.endIndex,in:value)
        for (regex,isISO) in [(Self.iso,true),(Self.russian,false)] {
            guard let match=regex.firstMatch(in:value,range:range), match.range==range else { continue }
            func number(_ group:Int) -> Int? {
                guard let r=Range(match.range(at:group),in:value) else { return nil }
                return Int(value[r])
            }
            guard let year=number(isISO ? 1:3), (1...9999).contains(year),
                  let month=number(2), (1...12).contains(month),
                  let day=number(isISO ? 3:1), (1...31).contains(day) else { return nil }
            let hour=number(4) ?? 0, minute=number(5) ?? 0, second=number(6) ?? 0
            guard (0...23).contains(hour), (0...59).contains(minute), (0...59).contains(second) else { return nil }
            let calendar=PersonalAgenda.calendar
            let components=DateComponents(year:year,month:month,day:day,hour:hour,minute:minute,second:second)
            guard let date=calendar.date(from:components) else { return nil }
            // Calendar can normalize 31 February. Compare all components
            // to the original; a fixed offset avoids imposing historical DST
            // rules on a wall clock whose actual timezone is unknown.
            let roundtrip=calendar.dateComponents([.year,.month,.day,.hour,.minute,.second],from:date)
            guard roundtrip.year==year,roundtrip.month==month,roundtrip.day==day,
                  roundtrip.hour==hour,roundtrip.minute==minute,roundtrip.second==second else { return nil }
            return PersonalHearingDate(date:date,hasKnownTime:number(4) != nil)
        }
        // Explicit offsets, UTC Z and arbitrary suffixes are not in the v3
        // contract. They remain unrecognized instead of silently shifting day.
        return nil
    }
}

/// A read-only local agenda over the four-field snapshot. No court calls,
/// stored tasks or additional refresh schedules are introduced here.
public enum PersonalAgendaPeriod: String, CaseIterable, Hashable {
    case today, nextSevenDays, upcoming
}
public enum PersonalAgendaDayRelation: Equatable {
    case past, today, tomorrow, later
}
public struct PersonalAgendaDay {
    public let day:Date
    public let cases:[PersonalReaderCase]
}
public struct PersonalAgenda {
    public let days:[PersonalAgendaDay]
    public let count:Int
    public let withoutDate:Int
    public let pastDate:Int

    public static var calendar:Calendar {
        var calendar=Calendar(identifier:.gregorian)
        // Fixed UTC+3 is only a sortable wall-clock representation, and
        // anchors the date filters to today's Moscow date. Do not convert
        // court times or infer their actual time zone from this calendar.
        calendar.timeZone=TimeZone(secondsFromGMT:3*3600)!
        calendar.locale=Locale(identifier:"ru_RU")
        return calendar
    }

    /// Relative date labels share the exact same Moscow-date anchor as filtering.
    /// A court wall-clock date remains synthetic: never convert its unknown zone.
    public static func dayRelation(_ date:Date,relativeTo reference:Date) -> PersonalAgendaDayRelation {
        let calendar=Self.calendar
        let day=calendar.startOfDay(for:date)
        let today=calendar.startOfDay(for:reference)
        if day<today { return .past }
        if day==today { return .today }
        if let tomorrow=calendar.date(byAdding:.day,value:1,to:today),day==tomorrow { return .tomorrow }
        return .later
    }

    public static func dateText(_ date:Date) -> String {
        let c=calendar.dateComponents([.year,.month,.day],from:date)
        return String(format:"%02d.%02d.%04d",c.day ?? 0,c.month ?? 0,c.year ?? 0)
    }
    public static func timeText(_ date:Date) -> String {
        let c=calendar.dateComponents([.hour,.minute],from:date)
        return String(format:"%02d:%02d",c.hour ?? 0,c.minute ?? 0)
    }

    private struct Entry {
        let index:Int
        let record:PersonalReaderCase
        let date:Date
        let knownTime:Bool
    }

    public static func build(cases:[PersonalReaderCase],period:PersonalAgendaPeriod,
                             now:Date=Date()) -> PersonalAgenda {
        let calendar=Self.calendar
        let today=calendar.startOfDay(for:now)
        let end:Date?
        switch period {
        case .today: end=calendar.date(byAdding:.day,value:1,to:today)
        case .nextSevenDays: end=calendar.date(byAdding:.day,value:7,to:today)
        case .upcoming: end=nil
        }
        var entries=[Entry]()
        var withoutDate=0, pastDate=0
        for (index,record) in cases.enumerated() {
            guard let hearing=PersonalHearingDate.parse(record.next_hearing) else { withoutDate+=1; continue }
            let date=hearing.date
            let day=calendar.startOfDay(for:date)
            guard day>=today else { pastDate+=1; continue }
            guard end.map({day<$0}) ?? true else { continue }
            entries.append(Entry(index:index,record:record,date:date,
                                 knownTime:hearing.hasKnownTime))
        }
        let grouped=Dictionary(grouping:entries) { calendar.startOfDay(for:$0.date) }
        let days=grouped.keys.sorted().map { day -> PersonalAgendaDay in
            let rows=(grouped[day] ?? []).sorted { lhs,rhs in
                // Unknown times follow scheduled time slots, not midnight.
                if lhs.knownTime != rhs.knownTime { return lhs.knownTime }
                if lhs.knownTime && lhs.date != rhs.date { return lhs.date<rhs.date }
                if lhs.record.number != rhs.record.number { return lhs.record.number<rhs.record.number }
                return lhs.index<rhs.index
            }
            return PersonalAgendaDay(day:day,cases:rows.map { $0.record })
        }
        return PersonalAgenda(days:days,count:entries.count,withoutDate:withoutDate,pastDate:pastDate)
    }
}

enum CourtDesign {
    static func rgb(_ value: UInt32) -> UIColor {
        UIColor(red: CGFloat((value >> 16) & 255) / 255,
                green: CGFloat((value >> 8) & 255) / 255,
                blue: CGFloat(value & 255) / 255, alpha: 1)
    }
    static func adaptive(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(uiColor: UIColor { traits in CourtDesign.rgb(traits.userInterfaceStyle == .dark ? dark : light) })
    }

    static let graphite = Color(uiColor: rgb(0x39404B))
    static let burgundy = adaptive(0x910029, 0xF5A5B9)
    static let brandRule = Color(uiColor: rgb(0x910029))
    static let canvas = adaptive(0xECF4F7, 0x181D24)
    static let surface = adaptive(0xFFFFFF, 0x252B34)
    static let raised = adaptive(0xF5F9FB, 0x303743)
    static let line = adaptive(0xCBD6DC, 0x48515E)
    static let text = adaptive(0x2A3039, 0xF4F6F8)
    static let muted = adaptive(0x5E6774, 0xC0C9D4)
    static let selected = adaptive(0xD6E2E8, 0x3D4856)

}

struct CourtBrandHeader: View {
    let title: String
    let subtitle: String

    var body: some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(spacing: 8) {
                Image(systemName: "building.columns")
                Text("CourtMonitor").fontWeight(.semibold)
            }
            .font(.footnote)
            .foregroundStyle(Color.white.opacity(0.9))
            Text(title)
                .font(.title2.weight(.bold))
                .foregroundStyle(Color.white)
                .accessibilityAddTraits(.isHeader)
            if !subtitle.isEmpty {
                Text(subtitle)
                    .font(.subheadline)
                    .foregroundStyle(Color.white.opacity(0.88))
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(CourtDesign.graphite)
        .overlay(alignment: .bottom) {
            Rectangle().fill(CourtDesign.brandRule).frame(height: 3)
        }
    }
}

struct CourtSectionHeading: View {
    let title: String
    var detail: String? = nil
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var headingTitle: some View {
        Text(title).font(.headline).foregroundStyle(CourtDesign.text)
            .fixedSize(horizontal: false, vertical: true)
    }

    var body: some View {
        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    headingTitle
                    if let detail = detail {
                        Text(detail).font(.footnote).foregroundStyle(CourtDesign.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    headingTitle
                    Spacer(minLength: 4)
                    if let detail = detail {
                        Text(detail).font(.footnote).foregroundStyle(CourtDesign.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isHeader)
        .padding(.horizontal, 16)
        .padding(.vertical, 11)
    }
}

struct CourtEmptyState: View {
    let icon: String
    let title: String
    let message: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Image(systemName: icon)
                .font(.title2)
                .foregroundStyle(CourtDesign.burgundy)
                .accessibilityHidden(true)
            Text(title).font(.headline).foregroundStyle(CourtDesign.text)
            Text(message).font(.subheadline).foregroundStyle(CourtDesign.muted)
        }
        .padding(20)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(CourtDesign.surface)
    }
}

struct CourtStatusLabel: View {
    let icon: String
    let title: String
    var emphasis: Bool = false

    var body: some View {
        Label(title, systemImage: icon)
            .font(.caption.weight(.medium))
            .foregroundStyle(emphasis ? CourtDesign.burgundy : CourtDesign.muted)
            .fixedSize(horizontal: false, vertical: true)
    }
}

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
            number.isEmpty ? "Номер дела не указан" : "Номер дела: "+number,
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
                parts.append("Время: "+PersonalAgenda.timeText(hearing.date)+", местное время суда, часовой пояс не указан")
            } else {
                parts.append("Время не указано")
            }
        } else {
            parts.append("Дата заседания в снимке не распознана")
        }
        return parts.joined(separator:". ")
    }
}

@available(iOS 16.0, *)
struct PersonalAccessibilityPreviewFixture: View {
    @State private var period:PersonalAgendaPeriod = .upcoming
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    private let fixtureReference=ISO8601DateFormatter().date(from:"2026-12-31T21:00:00Z")!

    // Deliberately obviously synthetic records; no client or court data.
    private let fixtureRows=[
        PersonalReaderCase(number:"SYNTH-01-LONG-REFERENCE-1234567890",court_name:"Учебный суд с намеренно длинным тестовым наименованием для проверки переноса строки",instance:"Первая инстанция, синтетический пример",next_hearing:"01.01.2027 00:01"),
        PersonalReaderCase(number:"SYNTH-02",court_name:"Учебный суд",instance:"",next_hearing:"01.01.2027"),
        PersonalReaderCase(number:"SYNTH-03",court_name:"Учебный суд",instance:"Тест",next_hearing:"31.12.2026 23:59"),
        PersonalReaderCase(number:"SYNTH-04",court_name:"Учебный суд",instance:"Тест",next_hearing:"31.02.2027"),
        PersonalReaderCase(number:"",court_name:"",instance:"",next_hearing:""),
        PersonalReaderCase(number:"SYNTH-05",court_name:"Учебный суд",instance:"Тест",next_hearing:"2027-01-02T00:01:00+05:00"),
        PersonalReaderCase(number:"SYNTH-06",court_name:"Учебный суд",instance:"Тест",next_hearing:"06.01.2027 14:30"),
        PersonalReaderCase(number:"SYNTH-07",court_name:"Учебный суд",instance:"Тест",next_hearing:"08.01.2027 15:45")
    ]

    private func periodTitle(_ value:PersonalAgendaPeriod) -> String {
        switch value {
        case .today: return "Сегодня (МСК)"
        case .nextSevenDays: return "7 календарных дней (МСК)"
        case .upcoming: return "Сегодня и далее (МСК)"
        }
    }

    private func dayTitle(_ date:Date,reference:Date) -> String {
        switch PersonalAgenda.dayRelation(date,relativeTo:reference) {
        case .today: return "Сегодня (МСК) · "+PersonalAgenda.dateText(date)
        case .tomorrow: return "Завтра (МСК) · "+PersonalAgenda.dateText(date)
        case .past,.later: return PersonalAgenda.dateText(date)
        }
    }

    private func row(_ c:PersonalReaderCase,agenda:Bool,reference:Date) -> some View {
        VStack(alignment:.leading,spacing:5) {
            Text("№ "+(c.number.isEmpty ? "не указан" : c.number)).font(.headline).foregroundStyle(CourtDesign.text)
                .fixedSize(horizontal:false,vertical:true)
            Text(c.court_name.isEmpty ? "Суд не указан" : c.court_name)
                .font(.subheadline).foregroundStyle(CourtDesign.muted)
                .fixedSize(horizontal:false,vertical:true)
            if !c.instance.isEmpty {
                Text(c.instance).font(.caption).foregroundStyle(CourtDesign.muted)
                    .fixedSize(horizontal:false,vertical:true)
            }
            if let hearing=PersonalHearingDate.parse(c.next_hearing) {
                let d=hearing.date
                let known=hearing.hasKnownTime
                let past=PersonalAgenda.dayRelation(d,relativeTo:reference) == .past
                let label=PersonalAgenda.dateText(d)+(known ? " "+PersonalAgenda.timeText(d)+" · местное время суда, пояс не указан" : " · время не указано")
                if agenda {
                    CourtStatusLabel(icon:"clock",title:known ? PersonalAgenda.timeText(d)+" · местное время суда, пояс не указан" : "Время не указано",emphasis:known)
                } else {
                    CourtStatusLabel(icon:"calendar",title:(past ? "Прошедшая дата в снимке: " : "")+label,emphasis:!past)
                }
            } else {
                CourtStatusLabel(icon:"calendar",title:c.next_hearing.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty ?
                    "Дата следующего заседания в снимке не указана" : "Дата заседания в снимке не распознана",emphasis:!c.next_hearing.isEmpty)
            }
        }.padding(.horizontal,16).padding(.vertical,12)
            .frame(maxWidth:.infinity,alignment:.leading).background(CourtDesign.surface)
            .accessibilityElement(children:.ignore)
            .accessibilityLabel(Text(PersonalCaseSpokenSummary.text(c,reference:reference)))
    }

    private var periodPicker:some View {
        Picker("Период заседаний",selection:$period) {
            ForEach(PersonalAgendaPeriod.allCases,id:\.self) { value in
                Text(periodTitle(value)).tag(value)
            }
        }
        .pickerStyle(.menu)
        .accessibilityLabel(Text("Период заседаний"))
        .accessibilityIdentifier("synthetic-calendar-period-picker")
    }

    @ViewBuilder
    private func agenda(_ cases:[PersonalReaderCase]) -> some View {
        // Capture once, so filtering, headings and rows agree even at midnight.
        let reference=fixtureReference
        let result=PersonalAgenda.build(cases:cases,period:period,now:reference)
        Group {
            if dynamicTypeSize.isAccessibilitySize {
                VStack(alignment:.leading,spacing:8) {
                    Text("Период").foregroundStyle(CourtDesign.text).accessibilityHidden(true)
                    periodPicker.frame(maxWidth:.infinity,alignment:.leading)
                }
            } else {
                HStack {
                    Text("Период").foregroundStyle(CourtDesign.text).accessibilityHidden(true)
                    Spacer(minLength:4)
                    periodPicker
                }
            }
        }.padding(16).frame(maxWidth:.infinity,alignment:.leading).background(CourtDesign.surface)
        CourtSectionHeading(title:"Назначения в снимке",detail:String(result.count))
        Text("Периоды считаются по календарной дате Москвы, включая сегодня. Время указано по данным суда; его часовой пояс неизвестен.")
            .font(.caption).foregroundStyle(CourtDesign.muted).padding(.horizontal,16).padding(.bottom,8)
        if result.days.isEmpty {
            CourtEmptyState(icon:"calendar",title:"Нет назначений в выбранном периоде",
                            message:"Это только сведения из снимка. Проверьте другой период или данные суда.")
        }
        ForEach(result.days,id:\.day) { day in
            CourtSectionHeading(title:dayTitle(day.day,reference:reference),detail:String(day.cases.count))
            ForEach(Array(day.cases.enumerated()),id:\.offset) { _,c in
                row(c,agenda:true,reference:reference)
                Divider().overlay(CourtDesign.line).padding(.leading,16)
            }
        }
        if result.withoutDate>0 || result.pastDate>0 {
            VStack(alignment:.leading,spacing:4) {
                if result.withoutDate>0 {
                    CourtStatusLabel(icon:"calendar.badge.questionmark",title:"Дел без указанной или распознанной даты: "+String(result.withoutDate))
                }
                if result.pastDate>0 {
                    CourtStatusLabel(icon:"clock.arrow.circlepath",title:"Дел с прошедшей датой в снимке: "+String(result.pastDate))
                }
                Text("Эти дела можно найти в реестре. Отсутствие новой даты не подтверждает отсутствие заседаний.")
                    .font(.caption).foregroundStyle(CourtDesign.muted)
            }.frame(maxWidth:.infinity,alignment:.leading).padding(16).background(CourtDesign.raised)
        }
    }

    var body: some View {
        NavigationStack {
            ScrollView {
                LazyVStack(alignment:.leading,spacing:0) {
                    CourtBrandHeader(title:"Синтетическая проверка календаря",
                                     subtitle:"Только тестовые сведения, без аккаунта")
                    agenda(fixtureRows)
                    CourtSectionHeading(title:"Реестр синтетических записей",detail:String(fixtureRows.count))
                    ForEach(Array(fixtureRows.enumerated()),id:\.offset) { _,c in
                        row(c,agenda:false,reference:fixtureReference)
                        Divider().overlay(CourtDesign.line).padding(.leading,16)
                    }
                }
            }
            .background(CourtDesign.canvas)
            .navigationTitle("Синтетическое демо")
        }
    }
}

@available(iOS 16.0, *)
struct PersonalAccessibilityPreviewFixture_Previews: PreviewProvider {
    static var previews: some View {
        Group {
            PersonalAccessibilityPreviewFixture()
                .environment(\.locale,Locale(identifier:"ru_RU"))
                .dynamicTypeSize(.large)
                .preferredColorScheme(.light)
                .previewLayout(.fixed(width:320,height:720))
                .previewDisplayName("320 pt · стандартный шрифт")
            PersonalAccessibilityPreviewFixture()
                .environment(\.locale,Locale(identifier:"ru_RU"))
                .dynamicTypeSize(.accessibility5)
                .preferredColorScheme(.light)
                .previewLayout(.fixed(width:320,height:720))
                .previewDisplayName("320 pt · AX5")
            PersonalAccessibilityPreviewFixture()
                .environment(\.locale,Locale(identifier:"ru_RU"))
                .dynamicTypeSize(.accessibility3)
                .preferredColorScheme(.dark)
                .previewLayout(.fixed(width:393,height:852))
                .previewDisplayName("393 pt · AX3 · тёмная тема")
        }
    }
}
