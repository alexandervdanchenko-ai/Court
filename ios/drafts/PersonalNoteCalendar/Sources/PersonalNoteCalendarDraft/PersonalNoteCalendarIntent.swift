import Foundation

/// Local selected record input. Not a storage model or LAN payload.
/// The caller must resolve it from its current local saved record.
public struct SelectedPersonalNote: CustomStringConvertible, CustomDebugStringConvertible {
    public let id:String
    public let version:Int64
    public let kind:String
    public let status:String
    public let title:String
    public let body:String
    public let day:String?
    public let dayEnd:String?
    public let start:String?
    public let end:String?
    public let zoneID:String?
    public var description:String { "SelectedPersonalNote(redacted)" }
    public var debugDescription:String { description }

    public init(id:String,version:Int64,kind:String,status:String,title:String,body:String,
                day:String?=nil,dayEnd:String?=nil,start:String?=nil,end:String?=nil,zoneID:String?=nil) {
        self.id=id; self.version=version; self.kind=kind; self.status=status
        self.title=title; self.body=body; self.day=day; self.dayEnd=dayEnd
        self.start=start; self.end=end; self.zoneID=zoneID
    }
}

/// Only values actually approved for the native editor. Civil days are not
/// instants; keep the exact local date and exclusive end, without UTC shifts.
/// Timed strings retain the user's offset and zone (no local-time guessing).
public enum PersonalNoteCalendarTiming: Equatable, CustomStringConvertible, CustomDebugStringConvertible {
    case allDay(first:String,lastInclusive:String,endExclusive:String)
    case timed(start:String,end:String,zoneID:String)
    public var description:String { "PersonalNoteCalendarTiming(redacted)" }
    public var debugDescription:String { description }
}


/// Editor-only, transient date projection. No calendar identifiers or store.
public struct PersonalNoteCalendarEditorValues: CustomStringConvertible, CustomDebugStringConvertible {
    public let title:String
    public let body:String?
    public let start:Date
    public let end:Date
    public let isAllDay:Bool
    public let timeZone:TimeZone?
    public var description:String { "PersonalNoteCalendarEditorValues(redacted)" }
    public var debugDescription:String { description }
}

public struct PersonalNoteCalendarIntent: Equatable, CustomStringConvertible, CustomDebugStringConvertible {
    public let title:String
    public let timing:PersonalNoteCalendarTiming
    public let body:String?
    public var description:String { "PersonalNoteCalendarIntent(redacted)" }
    public var debugDescription:String { description }

    /// The caller previews and obtains a manual editor action separately.
    /// No implicit action follows projection. Re-resolve on confirmation;
    /// changed/deleted/cancelled or undated records cannot be exported.
    public static func project(_ record:SelectedPersonalNote,selectedID:String,
                               selectedVersion:Int64,includeBody:Bool=false) -> PersonalNoteCalendarIntent? {
        guard let id=UUID(uuidString:record.id),id.uuidString.lowercased()==record.id,
              record.id==selectedID,record.version==selectedVersion,record.version>=1,
              record.kind=="note",record.status=="open",
              safeText(record.title,max:500),!record.title.trimmingCharacters(in:.whitespacesAndNewlines).isEmpty,
              safeText(record.body,max:50000) else { return nil }

        let timing:PersonalNoteCalendarTiming
        if let day=record.day {
            guard record.start==nil,record.end==nil,record.zoneID==nil,
                  civil(day) != nil else { return nil }
            let last=record.dayEnd ?? day
            guard last>=day,let endExclusive=nextDay(last) else { return nil }
            timing = .allDay(first:day,lastInclusive:last,endExclusive:endExclusive)
        } else {
            guard record.dayEnd==nil,let start=record.start,let end=record.end,let zoneID=record.zoneID,
                  zoneID.utf8.count<=128,(zoneID=="UTC" || TimeZone.knownTimeZoneIdentifiers.contains(zoneID)),
                  let zone=TimeZone(identifier:zoneID),let a=moment(start,zone:zone),let b=moment(end,zone:zone),
                  b.seconds>a.seconds || (b.seconds==a.seconds && b.fraction>a.fraction)
            else { return nil } // undated or invalid is not a calendar event
            timing = .timed(start:start,end:end,zoneID:zoneID)
        }
        return PersonalNoteCalendarIntent(title:record.title,timing:timing,body:includeBody && !record.body.isEmpty ? record.body:nil)
    }


    /// The native editor accepts floating local-day boundaries, not converted
    /// UTC midnights. Its display/save precision must be validated natively;
    /// fail closed on subminute appointments instead of rounding.
    public func editorValues(allDayZone:TimeZone) -> PersonalNoteCalendarEditorValues? {
        switch timing {
        case .allDay(let first,_,let endExclusive):
            guard let start=Self.localMidnight(first,zone:allDayZone),
                  let end=Self.localMidnight(endExclusive,zone:allDayZone),end>start else { return nil }
            return PersonalNoteCalendarEditorValues(title:title,body:body,start:start,end:end,
                                                    isAllDay:true,timeZone:nil)
        case .timed(let start,let end,let zoneID):
            guard let zone=TimeZone(identifier:zoneID),
                  let a=Self.moment(start,zone:zone),let b=Self.moment(end,zone:zone),
                  a.fraction==0,b.fraction==0,a.seconds%60==0,b.seconds%60==0,b.seconds>a.seconds else { return nil }
            return PersonalNoteCalendarEditorValues(title:title,body:body,
                start:Date(timeIntervalSince1970:Double(a.seconds)),end:Date(timeIntervalSince1970:Double(b.seconds)),
                isAllDay:false,timeZone:zone)
        }
    }

    private static func localMidnight(_ text:String,zone:TimeZone) -> Date? {
        guard let (year,month,day)=civil(text) else { return nil }
        var calendar=Calendar(identifier:.gregorian)
        calendar.timeZone=zone
        let components=DateComponents(year:year,month:month,day:day,hour:0,minute:0,second:0)
        guard let instant=calendar.date(from:components) else { return nil }
        let r=calendar.dateComponents([.year,.month,.day,.hour,.minute,.second],from:instant)
        guard r.year==year,r.month==month,r.day==day,r.hour==0,r.minute==0,r.second==0 else { return nil }
        return instant
    }

    private static func safeText(_ value:String,max:Int) -> Bool {
        value.unicodeScalars.count<=max && value.unicodeScalars.allSatisfy {
            let n=$0.value
            return n==9 || n==10 || (n>=32 && n != 127)
        }
    }

    private static func matches(_ value:String,_ pattern:String) -> Bool {
        value.range(of:"^(?:"+pattern+")$",options:.regularExpression)==(value.startIndex..<value.endIndex)
    }

    private static func daysInMonth(_ year:Int,_ month:Int) -> Int {
        switch month {
        case 2: return year%4==0 && (year%100 != 0 || year%400==0) ? 29:28
        case 4,6,9,11: return 30
        default: return 31
        }
    }

    private static func civil(_ text:String) -> (Int,Int,Int)? {
        guard matches(text,"[0-9]{4}-[0-9]{2}-[0-9]{2}") else { return nil }
        let parts=text.split(separator:"-").compactMap { Int($0) }
        guard parts.count==3,(1...9999).contains(parts[0]),(1...12).contains(parts[1]),
              (1...daysInMonth(parts[0],parts[1])).contains(parts[2]) else { return nil }
        return (parts[0],parts[1],parts[2])
    }

    private static func nextDay(_ text:String) -> String? {
        guard let (y,m,d)=civil(text) else { return nil }
        var year=y,month=m,day=d
        day+=1
        if day>daysInMonth(year,month) { day=1;month+=1 }
        if month>12 { month=1;year+=1 }
        guard year<=9999 else { return nil }
        return String(format:"%04d-%02d-%02d",year,month,day)
    }

    private static let timedPattern=try! NSRegularExpression(
        pattern:#"^([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.([0-9]{1,9}))?)?(Z|[+-][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)$"#)

    /// Validate the literal civil time + stated UTC offset against the IANA
    /// rules. The integer seconds + fractional part order is exact; preserve
    /// the original strings rather than round through a floating timestamp.
    private static func moment(_ text:String,zone:TimeZone) -> (seconds:Int64,fraction:Int)? {
        guard text.utf8.count<=40 else { return nil }
        let range=NSRange(text.startIndex..<text.endIndex,in:text)
        guard let match=timedPattern.firstMatch(in:text,range:range),match.range==range else { return nil }
        func part(_ i:Int) -> String? {
            guard let r=Range(match.range(at:i),in:text) else { return nil }
            return String(text[r])
        }
        guard let rawDay=part(1),let (year,month,day)=civil(rawDay),
              let hour=part(2).flatMap({ Int($0) }),(0...23).contains(hour),
              let minute=part(3).flatMap({ Int($0) }),(0...59).contains(minute),
              let rawOffset=part(6) else { return nil }
        let second=part(4).flatMap({ Int($0) }) ?? 0
        guard (0...59).contains(second) else { return nil }
        let rawFraction=part(5) ?? ""
        guard let fraction=Int(rawFraction+String(repeating:"0",count:9-rawFraction.count)) else { return nil }
        var offset=0
        if rawOffset != "Z" {
            let values=rawOffset.dropFirst().split(separator:":").compactMap { Int($0) }
            guard (2...3).contains(values.count),(0...18).contains(values[0]),(0...59).contains(values[1]) else { return nil }
            let secs=values.count==3 ? values[2]:0
            guard (0...59).contains(secs) else { return nil }
            offset=(values[0]*3600+values[1]*60+secs)*(rawOffset.first=="-" ? -1:1)
            guard abs(offset)<=18*3600 else { return nil }
        }
        var calendar=Calendar(identifier:.gregorian)
        calendar.timeZone=TimeZone(secondsFromGMT:0)!
        let components=DateComponents(year:year,month:month,day:day,hour:hour,minute:minute,second:second)
        guard let wall=calendar.date(from:components) else { return nil }
        let r=calendar.dateComponents([.year,.month,.day,.hour,.minute,.second],from:wall)
        guard r.year==year,r.month==month,r.day==day,r.hour==hour,r.minute==minute,r.second==second else { return nil }
        let instant=wall.addingTimeInterval(-Double(offset))
        guard zone.secondsFromGMT(for:instant)==offset else { return nil }
        return (Int64(instant.timeIntervalSince1970.rounded()),fraction)
    }
}
