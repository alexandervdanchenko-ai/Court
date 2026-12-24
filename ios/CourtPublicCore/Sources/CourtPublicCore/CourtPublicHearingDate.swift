import Foundation

/// V3 hearing times are court-local wall-clock values; the protocol does not
/// carry a court timezone. `date` is a synthetic sortable representation,
/// not a converted instant or a time to pass to a system calendar.
public struct CourtPublicHearingDate {
    public let date:Date
    public let hasKnownTime:Bool

    private static let iso = try! NSRegularExpression(
        pattern:#"^([0-9]{4})-([0-9]{2})-([0-9]{2})(?:[ T]([0-9]{1,2}):([0-9]{2})(?::([0-9]{2}))?)?$"#)
    private static let russian = try! NSRegularExpression(
        pattern:#"^([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{4})(?: ([0-9]{1,2}):([0-9]{2})(?::([0-9]{2}))?)?$"#)

    public static func parse(_ raw:String) -> CourtPublicHearingDate? {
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
            let calendar=CourtPublicHearingCalendar.calendar
            let components=DateComponents(year:year,month:month,day:day,hour:hour,minute:minute,second:second)
            guard let date=calendar.date(from:components) else { return nil }
            // Calendar can normalize 31 February. Compare all components
            // to the original; a fixed offset avoids imposing historical DST
            // rules on a wall clock whose actual timezone is unknown.
            let roundtrip=calendar.dateComponents([.year,.month,.day,.hour,.minute,.second],from:date)
            guard roundtrip.year==year,roundtrip.month==month,roundtrip.day==day,
                  roundtrip.hour==hour,roundtrip.minute==minute,roundtrip.second==second else { return nil }
            return CourtPublicHearingDate(date:date,hasKnownTime:number(4) != nil)
        }
        // Explicit offsets, UTC Z and arbitrary suffixes are not in the v3
        // contract. They remain unrecognized instead of silently shifting day.
        return nil
    }
}

/// Fixed wall-clock presentation helpers; no networking or time-zone inference.
public enum CourtPublicHearingCalendar {
    public static var calendar:Calendar {
        var calendar=Calendar(identifier:.gregorian)
        // Fixed UTC+3 is only a sortable wall-clock representation, and
        // anchors the date filters to today's Moscow date. Do not convert
        // court times or infer their actual time zone from this calendar.
        calendar.timeZone=TimeZone(secondsFromGMT:3*3600)!
        calendar.locale=Locale(identifier:"ru_RU")
        return calendar
    }

    public static func dateText(_ date:Date) -> String {
        let c=calendar.dateComponents([.year,.month,.day],from:date)
        return String(format:"%02d.%02d.%04d",c.day ?? 0,c.month ?? 0,c.year ?? 0)
    }
    public static func timeText(_ date:Date) -> String {
        let c=calendar.dateComponents([.hour,.minute],from:date)
        return String(format:"%02d:%02d",c.hour ?? 0,c.minute ?? 0)
    }

}
