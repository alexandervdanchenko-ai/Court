import CryptoKit
import Foundation

/// Personal v3 is a separate read-only protocol. It has no firm activation,
/// legacy sync key, journal, payment, remote command or arbitrary server path.
public enum PersonalReadError: Error, LocalizedError, Equatable {
    case invalidPair, invalidResponse, unavailable, accessDenied, rollback

    public var errorDescription: String? {
        switch self {
        case .invalidPair: return "Код личного подключения не принят."
        case .invalidResponse: return "Ответ личной синхронизации не прошёл проверку."
        case .unavailable: return "Личная синхронизация недоступна. Повторите проверку позже."
        case .accessDenied: return "Доступ истёк или отозван. Проверьте подписку и подключение телефона на ПК."
        case .rollback: return "Получен устаревший снимок. Сведения не обновлены."
        }
    }
}

public struct PersonalReaderPair: CustomStringConvertible, CustomDebugStringConvertible {
    public let origin: URL
    public let node: String
    public let device: String
    fileprivate let token: String
    fileprivate let key: SymmetricKey

    public var description: String { "PersonalReaderPair(redacted)" }
    public var debugDescription: String { description }

    /// The caller supplies an origin fixed by the signed app configuration,
    /// never read from the QR, preferences or an untrusted network response.
    public init(code: String, trustedOrigin: String) throws {
        guard code.utf8.count <= 2048,
              let expected=Self.strictOrigin(trustedOrigin),
              let c=URLComponents(string:code),
              c.scheme=="courtmon", c.host=="pair-personal", c.port==nil,
              c.user==nil, c.password==nil, c.fragment==nil, c.path.isEmpty,
              let items=c.queryItems, items.count==6 else { throw PersonalReadError.invalidPair }
        var values=[String:String]()
        for item in items {
            guard ["v","r","n","d","t","k"].contains(item.name),
                  values[item.name]==nil, let v=item.value, !v.isEmpty else { throw PersonalReadError.invalidPair }
            values[item.name]=v
        }
        guard values["v"]=="3", let url=values["r"], Self.strictOrigin(url)==expected,
              let n=values["n"], Self.alphabet(n,length:3...40),
              let d=values["d"], Self.alphabet(d,length:16...64),
              let t=values["t"], t.hasPrefix("ps1_"),
              Self.alphabet(String(t.dropFirst(4)),length:43...43),
              let k=values["k"], Self.alphabet(k,length:43...43),
              let bytes=Data(base64Encoded:k.replacingOccurrences(of:"-",with:"+").replacingOccurrences(of:"_",with:"/")+"="),
              bytes.count==32, bytes.base64EncodedString().replacingOccurrences(of:"+",with:"-")
                    .replacingOccurrences(of:"/",with:"_").replacingOccurrences(of:"=",with:"")==k
        else { throw PersonalReadError.invalidPair }
        origin=expected; node=n; device=d; token=t; key=SymmetricKey(data:bytes)
    }

    private static func alphabet(_ s:String,length:ClosedRange<Int>) -> Bool {
        length.contains(s.utf8.count) && s.utf8.allSatisfy {
            (65...90).contains($0) || (97...122).contains($0) || (48...57).contains($0) || $0==45 || $0==95
        }
    }

    private static func strictOrigin(_ s:String) -> URL? {
        guard s.utf8.count<=256, s.range(of:#"^https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?$"#,options:.regularExpression) != nil,
              let c=URLComponents(string:s), c.scheme=="https", let host=c.host, !host.isEmpty,
              c.user==nil,c.password==nil,c.query==nil,c.fragment==nil,
              c.path.isEmpty || c.path=="/",
              c.port.map({ (1...65535).contains($0) }) ?? true else { return nil }
        var result=URLComponents()
        result.scheme="https"; result.host=host.lowercased()
        if c.port != 443 { result.port=c.port }
        return result.url
    }
}

public struct PersonalReaderAccess: Codable, Equatable {
    public let checked_at: Int64
    public let subscription_until: Int64
    public let access_until: Int64

    /// Conservative presentation lease: account for local clock skew and the
    /// entire request duration, and never extend the existing one-minute check.
    public func presentationSeconds(now:Date=Date(),requestElapsed:TimeInterval=0) -> TimeInterval {
        guard requestElapsed.isFinite,requestElapsed>=0 else { return 0 }
        return max(0,min(60,min(Double(access_until)-now.timeIntervalSince1970,
                                Double(access_until)-Double(checked_at)-requestElapsed)))
    }
}


/** Bounded, memory-only retry permission for the already authenticated v3
 * reader. This does not authorize presentation or create a durable grant. */
public struct PersonalReaderForegroundRetry {
    private var verifiedAt:TimeInterval=0
    private var wallDeadline:TimeInterval=0
    private var uptimeDeadline:TimeInterval=0
    private var failures=0

    public init() {}

    public mutating func clear() {
        verifiedAt=0; wallDeadline=0; uptimeDeadline=0; failures=0
    }

    public mutating func authenticated(access:PersonalReaderAccess,now:Date,uptime:TimeInterval,
                                       requestElapsed:TimeInterval) {
        clear()
        let wall=now.timeIntervalSince1970
        guard wall.isFinite,wall>0,uptime.isFinite,uptime>=0,
              access.presentationSeconds(now:now,requestElapsed:requestElapsed)>0 else { return }
        // Never retry past the actual server access or a five-minute local
        // recovery window, whichever is shorter; display remains capped at 60s.
        let seconds=min(300,min(Double(access.access_until)-wall,
                               Double(access.access_until)-Double(access.checked_at)-requestElapsed))
        guard seconds.isFinite,seconds>0 else { return }
        verifiedAt=wall; wallDeadline=wall+seconds; uptimeDeadline=uptime+seconds
    }

    public func isCurrent(now:Date,uptime:TimeInterval) -> Bool {
        let wall=now.timeIntervalSince1970
        return verifiedAt>0 && wall>=verifiedAt && wall<wallDeadline &&
               uptime.isFinite && uptime>=0 && uptime<uptimeDeadline
    }

    public mutating func nextDelay(after failure:PersonalReadError,now:Date,uptime:TimeInterval) -> TimeInterval? {
        guard failure == .unavailable,isCurrent(now:now,uptime:uptime) else {
            clear(); return nil
        }
        let delay:[TimeInterval]=[5,10,20,45]
        let seconds=delay[min(failures,3)]
        failures=min(failures+1,3)
        guard seconds<wallDeadline-now.timeIntervalSince1970,seconds<uptimeDeadline-uptime else {
            clear(); return nil
        }
        return seconds
    }
}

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

/// Classify the existing snapshot date only. No date can mean invalid or
/// missing source data; a past date never means the hearing was completed.
public enum PersonalRegistryFilter: String, CaseIterable, Hashable {
    case all, upcoming, withoutDate, pastDate

    public func includes(_ record:PersonalReaderCase,today:Date) -> Bool {
        guard self != .all else { return true }
        guard let hearing=PersonalHearingDate.parse(record.next_hearing) else {
            return self == .withoutDate
        }
        let calendar=PersonalAgenda.calendar
        let day=calendar.startOfDay(for:hearing.date)
        let boundary=calendar.startOfDay(for:today)
        switch self {
        case .all: return true
        case .upcoming: return day >= boundary
        case .withoutDate: return false
        case .pastDate: return day < boundary
        }
    }
}

/// A read-only local agenda over the four-field snapshot. No court calls,
/// stored tasks or additional refresh schedules are introduced here.
public enum PersonalAgendaPeriod: String, CaseIterable, Hashable {
    case today, nextSevenDays, upcoming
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

public struct PersonalReaderSnapshot: Codable, Equatable {
    public let v: Int
    public let node: String
    public let upload_id: String
    public let generated: Int64
    public let cases: [PersonalReaderCase]

    /// The desktop sends unchanged snapshots every 30 minutes. Warn, but do
    /// not mistake an old encrypted snapshot for a failed license check.
    public func isStale(checkedAt:Int64) -> Bool {
        Double(checkedAt)-Double(generated)>45*60
    }
}
/// Selection stores no case data and cannot resolve against a different
/// authenticated snapshot. V3 has no stable per-case identifier; equal rows
/// in the same snapshot contain exactly the same visible fields.
public struct PersonalReaderSelection {
    private let node:String
    private let uploadID:String
    private let index:Int

    public init?(record:PersonalReaderCase,snapshot:PersonalReaderSnapshot) {
        guard let index=snapshot.cases.firstIndex(of:record) else { return nil }
        self.node=snapshot.node
        self.uploadID=snapshot.upload_id
        self.index=index
    }

    public func resolve(in snapshot:PersonalReaderSnapshot) -> PersonalReaderCase? {
        guard snapshot.node==node,snapshot.upload_id==uploadID,snapshot.cases.indices.contains(index) else {
            return nil
        }
        return snapshot.cases[index]
    }
}

public struct PersonalReaderCursor: Codable, Equatable {
    public let sequence: Int64
    public let uploadID: String
    public let sha256: String
    public let generated: Int64

    public init(sequence: Int64, uploadID: String, sha256: String, generated: Int64) {
        self.sequence=sequence; self.uploadID=uploadID; self.sha256=sha256; self.generated=generated
    }
}
public struct PersonalReaderResult {
    public let access: PersonalReaderAccess
    public let cursor: PersonalReaderCursor?
    public let snapshot: PersonalReaderSnapshot?
}

private struct PersonalReaderItem: Decodable {
    let node_id: String
    let server_seq: Int64
    let upload_id: String
    let sha256: String
    let received_at: String
    let blob_b64: String
}
private struct PersonalReaderEnvelope: Decodable {
    let access: PersonalReaderAccess
    let items: [PersonalReaderItem]
}

public enum PersonalReaderProtocol {
    public static let maxPlainBytes=4*1024*1024
    public static let maxResponseBytes=6*1024*1024

    /// A fixed, read-only endpoint. Always request the newest envelope; reopening
    /// the app may re-read the same authenticated snapshot with the same cursor.
    /// No credentials are passed in URL queries.
    public static func request(for pair:PersonalReaderPair) throws -> URLRequest {
        guard var url=URLComponents(url:pair.origin,resolvingAgainstBaseURL:false) else {
            throw PersonalReadError.invalidPair
        }
        url.path="/api/sync/snapshot"
        url.queryItems=[URLQueryItem(name:"node_id",value:pair.node),URLQueryItem(name:"after",value:"0")]
        guard let endpoint=url.url else { throw PersonalReadError.invalidPair }
        var r=URLRequest(url:endpoint,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:20)
        r.httpMethod="GET"
        r.setValue("Bearer "+pair.token,forHTTPHeaderField:"Authorization")
        r.setValue(pair.device,forHTTPHeaderField:"X-CourtMon-Install-Id")
        r.setValue("application/json",forHTTPHeaderField:"Accept")
        r.setValue("no-store",forHTTPHeaderField:"Cache-Control")
        return r
    }

    public static func decode(_ data:Data,pair:PersonalReaderPair,previous:PersonalReaderCursor?,
                              now:Date=Date()) throws -> PersonalReaderResult {
        guard !data.isEmpty, data.count<=maxResponseBytes else { throw PersonalReadError.invalidResponse }
        do {
            // Validate field allowlists before decoding, rather than silently
            // accepting legacy or unexpected fields from an encrypted payload.
            let root=try JSONSerialization.jsonObject(with:data)
            guard let obj=root as? [String:Any], Set(obj.keys)==Set(["access","items"]),
                  let access=obj["access"] as? [String:Any],
                  Set(access.keys)==Set(["checked_at","subscription_until","access_until"]),
                  let rows=obj["items"] as? [[String:Any]], rows.count<=1,
                  rows.allSatisfy({ Set($0.keys)==Set(["node_id","server_seq","upload_id","sha256","received_at","blob_b64"]) })
            else { throw PersonalReadError.invalidResponse }
            let envelope=try JSONDecoder().decode(PersonalReaderEnvelope.self,from:data)
            let a=envelope.access
            let local=Int64(now.timeIntervalSince1970)
            guard a.checked_at>0,a.checked_at<=local+300,a.checked_at>=local-300,
                  a.access_until>a.checked_at,a.access_until<=a.subscription_until,
                  a.access_until-a.checked_at<=31*86400 else { throw PersonalReadError.invalidResponse }
            guard a.access_until>local else { throw PersonalReadError.accessDenied }
            guard let item=envelope.items.first else {
                if previous != nil { throw PersonalReadError.rollback }
                return PersonalReaderResult(access:a,cursor:nil,snapshot:nil)
            }
            guard item.node_id==pair.node,item.server_seq>0,
                  let id=UUID(uuidString:item.upload_id),id.uuidString.lowercased()==item.upload_id,
                  item.sha256.range(of:#"^[0-9a-f]{64}$"#,options:.regularExpression) != nil,
                  item.received_at.utf8.count<=64 else { throw PersonalReadError.invalidResponse }
            if let p=previous {
                guard item.server_seq>=p.sequence else { throw PersonalReadError.rollback }
                if item.server_seq==p.sequence {
                    guard item.upload_id==p.uploadID,item.sha256==p.sha256 else { throw PersonalReadError.rollback }
                } else if item.upload_id==p.uploadID { throw PersonalReadError.rollback }
            }
            let blob=try StrictBase64.decode(item.blob_b64,maxBytes:maxPlainBytes+28)
            guard blob.count>=28 else { throw PersonalReadError.invalidResponse }
            let hash=SHA256.hash(data:blob).map { String(format:"%02x",$0) }.joined()
            guard hash==item.sha256 else { throw PersonalReadError.invalidResponse }
            let aad=Data(("courtmon-personal/3|"+pair.node+"|"+item.upload_id).utf8)
            let plain=try AES.GCM.open(AES.GCM.SealedBox(combined:blob),using:pair.key,authenticating:aad)
            guard plain.count<=maxPlainBytes,
                  let payload=try JSONSerialization.jsonObject(with:plain) as? [String:Any],
                  Set(payload.keys)==Set(["v","node","upload_id","generated","cases"]),
                  let cases=payload["cases"] as? [[String:Any]],
                  cases.allSatisfy({ row in Set(row.keys)==Set(["number","court_name","instance","next_hearing"]) &&
                      row.values.allSatisfy { value in
                          guard let text=value as? String else { return false }
                          return text.unicodeScalars.count<=512
                      }
                  }) else { throw PersonalReadError.invalidResponse }
            let snapshot=try JSONDecoder().decode(PersonalReaderSnapshot.self,from:plain)
            guard snapshot.v==3,snapshot.node==pair.node,snapshot.upload_id==item.upload_id,
                  snapshot.generated>0,snapshot.generated<=a.checked_at+300 else { throw PersonalReadError.invalidResponse }
            if let p=previous, snapshot.generated<p.generated { throw PersonalReadError.rollback }
            let cursor=PersonalReaderCursor(sequence:item.server_seq,uploadID:item.upload_id,
                                           sha256:item.sha256,generated:snapshot.generated)
            return PersonalReaderResult(access:a,cursor:cursor,snapshot:snapshot)
        } catch let error as PersonalReadError { throw error }
        catch { throw PersonalReadError.invalidResponse }
    }
}
