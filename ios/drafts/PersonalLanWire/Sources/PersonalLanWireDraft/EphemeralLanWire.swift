import CoreFoundation
import CryptoKit
import CourtPublicCore
import Foundation

/// Draft wire parser only. Do not call with bytes from an unauthenticated
/// connection. This package has no network client or certificate trust override.
public enum EphemeralLanWireError: Error, Equatable {
    case invalidInvite, invalidClaim, invalidResponse, accessDenied, rollback
}

private func matches(_ text:String,_ pattern:String) -> Bool {
    text.range(of:"^(?:"+pattern+")$",options:.regularExpression) == (text.startIndex..<text.endIndex)
}

private func privateOrigin(_ raw:String) -> URL? {
    guard raw.utf8.count<=256,
          matches(raw,"https://(?:0|[1-9][0-9]{0,2})(?:[.](?:0|[1-9][0-9]{0,2})){3}:[0-9]{1,5}/?"),
          let c=URLComponents(string:raw),let host=c.host,let port=c.port,(1...65535).contains(port),
          c.scheme=="https",c.user==nil,c.password==nil,c.query==nil,c.fragment==nil,
          c.path.isEmpty || c.path=="/" else { return nil }
    let parts=host.split(separator:".",omittingEmptySubsequences:false).compactMap{Int($0)}
    guard parts.count==4,parts.allSatisfy({ (0...255).contains($0) }),
          parts[0]==10 || (parts[0]==172 && (16...31).contains(parts[1])) ||
          (parts[0]==192 && parts[1]==168) else { return nil }
    return URL(string:"https://"+host+":"+String(port))
}

public struct EphemeralLanInvite: CustomStringConvertible, CustomDebugStringConvertible {
    public let origin:URL
    public let node:String
    public let device:String
    public let spkiSHA256:String
    // Intentionally not Codable or publicly exposed. A future personal-only
    // transport must pass pinned TLS before consuming this invitation.
    fileprivate let inviteToken:String
    fileprivate let key:SymmetricKey
    public var description:String { "EphemeralLanInvite(redacted)" }
    public var debugDescription:String { description }

    public init(code:String) throws {
        guard code.utf8.count<=2048,
              let c=URLComponents(string:code),c.scheme=="courtmon",c.host=="pair-personal",
              c.user==nil,c.password==nil,c.port==nil,c.path.isEmpty,c.fragment==nil,
              let items=c.queryItems,items.count==7 else { throw EphemeralLanWireError.invalidInvite }
        var values=[String:String]()
        for item in items {
            guard ["v","r","n","d","t","k","fp"].contains(item.name),
                  values[item.name]==nil,let value=item.value,!value.isEmpty else { throw EphemeralLanWireError.invalidInvite }
            values[item.name]=value
        }
        // Only a new one-use QR is accepted. No stored pl1 code or v3 token.
        guard values["v"]=="4",let rawOrigin=values["r"],let origin=privateOrigin(rawOrigin),
              let node=values["n"],matches(node,"[A-Za-z0-9_-]{3,40}"),
              let device=values["d"],matches(device,"[A-Za-z0-9_-]{16,64}"),
              let pin=values["fp"],matches(pin,"[a-f0-9]{64}"),
              let token=values["t"],matches(token,"pq1_[A-Za-z0-9_-]{43}"),
              let encoded=values["k"],matches(encoded,"[A-Za-z0-9_-]{43}"),
              let bytes=Data(base64Encoded:encoded.replacingOccurrences(of:"-",with:"+").replacingOccurrences(of:"_",with:"/")+"="),
              bytes.count==32,bytes.base64EncodedString().replacingOccurrences(of:"+",with:"-")
                    .replacingOccurrences(of:"/",with:"_").replacingOccurrences(of:"=",with:"")==encoded
        else { throw EphemeralLanWireError.invalidInvite }
        self.origin=origin; self.node=node; self.device=device; self.spkiSHA256=pin
        self.inviteToken=token; self.key=SymmetricKey(data:bytes)
    }

    // Only the future package-owned transport may use this plan. No request
    // is executed and the one-use invitation is not exposed as a stored key.
    func pairingPlan(id:UUID,generation:UUID) -> EphemeralLanRequestPlan {
        EphemeralLanRequestPlan(id:id,generation:generation,kind:.pair,
            url:URL(string:origin.absoluteString+"/api/personal/pair")!,
            pin:spkiSHA256,device:device,token:inviteToken,schema:4)
    }

    /// The caller must first obtain explicit user consent AND perform pinned
    /// TLS POST /api/personal/pair. This decodes the resulting body only.
    public func claimed(response:Data,consented:Bool,publicDetails:Bool) throws -> EphemeralLanSession {
        guard consented,response.count<=1024 else { throw EphemeralLanWireError.invalidClaim }
        do {
            let obj=try strictObject(response)
            guard Set(obj.keys)==Set(["token"]),let token=obj["token"] as? String,
                  matches(token,"pl1_[A-Za-z0-9_-]{43}") else { throw EphemeralLanWireError.invalidClaim }
            return EphemeralLanSession(invite:self,token:token,publicDetails:publicDetails)
        } catch { throw EphemeralLanWireError.invalidClaim }
    }
}

public struct EphemeralLanPublicDetails: CustomStringConvertible, CustomDebugStringConvertible {
    public let hearingType:String
    public let hearingDate:String?
    public let hearingTime:String?
    public let room:String
    public let plaintiffs:[String]
    public let defendants:[String]
    public let participantsComplete:Bool
    public let plaintiffTotal:Int?
    public let defendantTotal:Int?
    public var description:String { "EphemeralLanPublicDetails(redacted)" }
    public var debugDescription:String { description }
}

public struct EphemeralLanCase: CustomStringConvertible, CustomDebugStringConvertible {
    public let number:String
    public let courtName:String
    public let instance:String
    public let nextHearing:String
    public let caseRef:String?
    public let publicURL:String?
    public let uid:String?
    public let details:EphemeralLanPublicDetails?
    public var description:String { "EphemeralLanCase(redacted)" }
    public var debugDescription:String { description }
}

public struct EphemeralLanSnapshot: CustomStringConvertible, CustomDebugStringConvertible {
    public let version:Int
    public let generated:Int64
    public let checkedAt:Int64
    public let ownerUntil:Int64
    public let accessUntil:Int64
    public let cases:[EphemeralLanCase]
    fileprivate let presentationLease:UUID
    public var description:String { "EphemeralLanSnapshot(redacted)" }
    public var debugDescription:String { description }
}

/// In-memory parser for one claim. No serialization, persistence, discovery,
/// request dispatch or license/UI authorization. On any failure no cursor is
/// advanced. Explicit denial must discard the session in the future caller.
public struct EphemeralLanSession: CustomStringConvertible, CustomDebugStringConvertible {
    private let invite:EphemeralLanInvite
    private let claimedToken:String
    private let publicDetails:Bool
    private var sequence:Int64=0
    private var uploadID=""
    private var hash=""
    private var generated:Int64=0
    private var ownerUntil:Int64?=nil
    private var revoked=false
    private var presentationLease:UUID?=nil
    private var presentationIssuedAt:Int64=0
    private var presentationUptime:TimeInterval=0
    private var presentationDeadline:TimeInterval=0
    public var description:String { "EphemeralLanSession(redacted)" }
    public var debugDescription:String { description }

    fileprivate init(invite:EphemeralLanInvite,token:String,publicDetails:Bool) {
        self.invite=invite;self.claimedToken=token;self.publicDetails=publicDetails
    }

    func snapshotPlan(id:UUID,generation:UUID) throws -> EphemeralLanRequestPlan {
        guard !revoked else { throw EphemeralLanWireError.accessDenied }
        // The PC accepts one exact path/query. QR node has validated alphabet.
        return EphemeralLanRequestPlan(id:id,generation:generation,kind:.snapshot,
            url:URL(string:invite.origin.absoluteString+"/api/personal/snapshot?node_id="+invite.node+"&after=0")!,
            pin:invite.spkiSHA256,device:invite.device,token:claimedToken,schema:publicDetails ? 5 : 4)
    }

    mutating func invalidatePresentation() { presentationLease=nil }

    public mutating func revoke() {
        revoked=true
        presentationLease=nil
    }

    /// Feed only the exact body of a PIN-authenticated successful GET
    /// /api/personal/snapshot. HTTP status handling belongs to the future
    /// transport: 401/403 revoke; 422/503 are unavailable, not authorization.
    public mutating func decode(_ data:Data,now:Int64,uptime:TimeInterval=ProcessInfo.processInfo.systemUptime,requestElapsed:TimeInterval=0) throws -> EphemeralLanSnapshot {
        // A failed refresh never leaves an older view lease valid.
        presentationLease=nil
        guard !revoked else { throw EphemeralLanWireError.accessDenied }
        guard !data.isEmpty,data.count<=6*1024*1024,now>=1,now<=4_102_444_800,uptime.isFinite,uptime>=0,requestElapsed.isFinite,requestElapsed>=0 else {
            throw EphemeralLanWireError.invalidResponse
        }
        do {
            let env=try strictObject(data)
            guard Set(env.keys)==Set(["access","items"]),
                  let access=env["access"] as? [String:Any],Set(access.keys)==Set(["checked_at","subscription_until","access_until"]),
                  let checked=integer(access["checked_at"]),let paid=integer(access["subscription_until"]),
                  let until=integer(access["access_until"]),checked>0,checked>=now-300,checked<=now+300,
                  until>checked,until<=paid,paid<=4_102_444_800,until-checked<=60,paid-checked<=7200,
                  let rows=env["items"] as? [[String:Any]],rows.count==1 else {
                throw EphemeralLanWireError.invalidResponse
            }
            guard until>now,paid>now else { revoke();throw EphemeralLanWireError.accessDenied }
            if let old=ownerUntil {
                guard now<old else { revoke();throw EphemeralLanWireError.accessDenied }
                guard paid<=old else { throw EphemeralLanWireError.invalidResponse }
            }
            let row=rows[0]
            guard Set(row.keys)==Set(["node_id","server_seq","upload_id","sha256","received_at","blob_b64"]),
                  row["node_id"] as? String==invite.node,
                  let seq=integer(row["server_seq"]),seq>0,
                  let id=row["upload_id"] as? String,let uuid=UUID(uuidString:id),uuid.uuidString.lowercased()==id,
                  let digest=row["sha256"] as? String,matches(digest,"[a-f0-9]{64}"),
                  let received=row["received_at"] as? String,received.utf8.count<=64,
                  let encoded=row["blob_b64"] as? String else { throw EphemeralLanWireError.invalidResponse }
            if sequence>0 {
                guard seq>=sequence else { throw EphemeralLanWireError.rollback }
                if seq==sequence {
                    guard id==uploadID,digest==hash else { throw EphemeralLanWireError.rollback }
                } else if id==uploadID { throw EphemeralLanWireError.rollback }
            }
            let blob=try StrictBase64.decode(encoded,maxBytes:4*1024*1024+28)
            guard blob.count>=28,
                  SHA256.hash(data:blob).map({String(format:"%02x",$0)}).joined()==digest else {
                throw EphemeralLanWireError.invalidResponse
            }
            let aad=Data(("courtmon-personal/3|"+invite.node+"|"+id).utf8)
            let plain=try AES.GCM.open(AES.GCM.SealedBox(combined:blob),using:invite.key,authenticating:aad)
            guard plain.count<=4*1024*1024 else { throw EphemeralLanWireError.invalidResponse }
            let projection=try strictObject(plain)
            guard Set(projection.keys)==Set(["v","node","upload_id","generated","cases"]),
                  let version=integer(projection["v"]),version==4 || (version==5 && publicDetails),
                  projection["node"] as? String==invite.node,projection["upload_id"] as? String==id,
                  let stamp=integer(projection["generated"]),stamp>0,stamp<=checked+300,
                  let cases=projection["cases"] as? [[String:Any]] else { throw EphemeralLanWireError.invalidResponse }
            guard stamp>=generated else { throw EphemeralLanWireError.rollback }
            var refs=Set<String>()
            let decoded=try cases.map { try decodeCase($0,version:version,refs:&refs) }
            // Account for elapsed request time before committing the cursor.
            // A response cannot acquire a fresh 60-second lease after delay.
            let remaining=min(60,min(Double(until-now),Double(paid-now)))-requestElapsed
            guard remaining>0 else { throw EphemeralLanWireError.accessDenied }
            // Commit cursor only after every authenticated row validates.
            sequence=seq;uploadID=id;hash=digest;generated=stamp;ownerUntil=paid
            let lease=UUID()
            presentationLease=lease
            presentationIssuedAt=now
            presentationUptime=uptime
            presentationDeadline=uptime+remaining
            return EphemeralLanSnapshot(version:Int(version),generated:stamp,checkedAt:checked,ownerUntil:paid,accessUntil:until,cases:decoded,presentationLease:lease)
        } catch let error as EphemeralLanWireError { throw error }
        catch { throw EphemeralLanWireError.invalidResponse }
    }

    /// Draft-only pure projection. Do not retain the result beyond this view
    /// lease. A future foreground UI must re-resolve on every display/action,
    /// clear on lock/background/failure/denial and own a single session.
    private mutating func requirePresentationLease(_ snapshot:EphemeralLanSnapshot,now:Int64,
                                                   uptime:TimeInterval,foreground:Bool) throws {
        guard foreground,!revoked else {
            presentationLease=nil
            throw EphemeralLanWireError.accessDenied
        }
        guard let lease=presentationLease,lease==snapshot.presentationLease,
              snapshot.version==4 || (snapshot.version==5 && publicDetails)
        else { throw EphemeralLanWireError.accessDenied }
        guard now>=presentationIssuedAt,now<snapshot.accessUntil,now<snapshot.ownerUntil,
              uptime.isFinite,uptime>=presentationUptime,uptime<presentationDeadline else {
            presentationLease=nil
            throw EphemeralLanWireError.accessDenied
        }
    }

    public mutating func presentation(at index:Int,in snapshot:EphemeralLanSnapshot,now:Int64,
                                      uptime:TimeInterval=ProcessInfo.processInfo.systemUptime,
                                      foreground:Bool) throws -> EphemeralLanPublicCardPresentation {
        try requirePresentationLease(snapshot,now:now,uptime:uptime,foreground:foreground)
        guard snapshot.cases.indices.contains(index) else { throw EphemeralLanWireError.accessDenied }
        return EphemeralLanPublicCardPresentation(record:snapshot.cases[index],
                                                  detailsAllowed:snapshot.version==5 && publicDetails,
                                                  snapshotGenerated:snapshot.generated)
    }

    /// Current lease only, even when the snapshot has no dated rows.
    /// No system timezone conversion, persistence or network operation.
    mutating func calendar(in snapshot:EphemeralLanSnapshot,fromDay:String,throughDay:String,
                           now:Int64,uptime:TimeInterval,foreground:Bool) throws -> EphemeralLanCalendarPresentation {
        try requirePresentationLease(snapshot,now:now,uptime:uptime,foreground:foreground)
        guard validDate(fromDay),validDate(throughDay),fromDay<=throughDay
        else { throw EphemeralLanCalendarError.invalidRange }
        return EphemeralLanCalendarPresentation(records:snapshot.cases,
            detailsAllowed:snapshot.version==5 && publicDetails,fromDay:fromDay,throughDay:throughDay)
    }
}

private func integer(_ value:Any?) -> Int64? {
    guard let n=value as? NSNumber,CFGetTypeID(n) != CFBooleanGetTypeID(),
          ["c","s","i","l","q","C","S","I","L","Q"].contains(String(cString:n.objCType)),
          let exact=Int64(n.stringValue) else { return nil }
    return exact
}

private func decodeCase(_ row:[String:Any],version:Int64,refs:inout Set<String>) throws -> EphemeralLanCase {
    let base: Set<String> = ["number","court_name","instance","next_hearing"]
    let keys=Set(row.keys).subtracting(["details"])
    let linked=keys != base
    guard !linked || keys==base.union(["case_ref","public_url"]) || keys==base.union(["case_ref","public_url","uid"]),
          row["details"]==nil || (linked && version==5) else { throw EphemeralLanWireError.invalidResponse }
    func field(_ key:String) throws -> String {
        guard let value=row[key] as? String,value.unicodeScalars.count<=512 else { throw EphemeralLanWireError.invalidResponse }
        return value
    }
    var ref:String?=nil,url:String?=nil,uid:String?=nil,details:EphemeralLanPublicDetails?=nil
    if linked {
        let r=try field("case_ref"),u=try field("public_url")
        if row["uid"] != nil { uid=try field("uid") }
        guard PublicCaseLink.validRef(r),PublicCaseLink.canonical(u)==u,PublicCaseLink.validUid(uid),
              refs.insert(r).inserted else { throw EphemeralLanWireError.invalidResponse }
        ref=r;url=u
    }
    if let raw=row["details"] {
        guard let obj=raw as? [String:Any] else { throw EphemeralLanWireError.invalidResponse }
        details=try decodeDetails(obj)
    }
    return try EphemeralLanCase(number:field("number"),courtName:field("court_name"),instance:field("instance"),
                                nextHearing:field("next_hearing"),caseRef:ref,publicURL:url,uid:uid,details:details)
}

private func validDate(_ raw:String) -> Bool {
    guard matches(raw,"[0-9]{4}-[0-9]{2}-[0-9]{2}") else { return false }
    let parts=raw.split(separator:"-").compactMap{Int($0)}
    guard parts.count==3,(1900...9998).contains(parts[0]),(1...12).contains(parts[1]) else { return false }
    let y=parts[0],leap=(y%4==0 && (y%100 != 0 || y%400==0))
    let days=[31,leap ? 29 : 28,31,30,31,30,31,31,30,31,30,31]
    return (1...days[parts[1]-1]).contains(parts[2])
}

private func decodeDetails(_ obj:[String:Any]) throws -> EphemeralLanPublicDetails {
    let required: Set<String> = ["hearing_type","hearing_date","hearing_time","room","plaintiffs","defendants","participants_complete"]
    let optional: Set<String> = ["plaintiff_total","defendant_total"]
    let keys=Set(obj.keys)
    guard required.isSubset(of:keys),keys.isSubset(of:required.union(optional)),
          let kind=obj["hearing_type"] as? String,["hearing","preliminary","conversation","interview","preparation","unknown"].contains(kind),
          let room=obj["room"] as? String,safeText(room,nonempty:false),
          let plaintiffs=obj["plaintiffs"] as? [String],plaintiffs.allSatisfy({safeText($0,nonempty:true)}),
          let defendants=obj["defendants"] as? [String],defendants.allSatisfy({safeText($0,nonempty:true)}),
          let completeRaw=obj["participants_complete"] as? NSNumber,CFGetTypeID(completeRaw)==CFBooleanGetTypeID()
    else { throw EphemeralLanWireError.invalidResponse }
    let complete=completeRaw.boolValue
    func nullable(_ name:String) throws -> String? {
        if obj[name] is NSNull { return nil }
        guard let value=obj[name] as? String else { throw EphemeralLanWireError.invalidResponse }
        return value
    }
    let day=try nullable("hearing_date"),clock=try nullable("hearing_time")
    guard day.map(validDate) ?? true,
          clock.map({day != nil && matches($0,"(?:[01][0-9]|2[0-3]):[0-5][0-9]")}) ?? true
    else { throw EphemeralLanWireError.invalidResponse }
    func total(_ key:String,_ count:Int) throws -> Int? {
        guard obj[key] != nil else { return nil }
        guard let n=integer(obj[key]),n>=Int64(count),n<=2_147_483_647,!complete || n==Int64(count) else {
            throw EphemeralLanWireError.invalidResponse
        }
        return Int(n)
    }
    return try EphemeralLanPublicDetails(hearingType:kind,hearingDate:day,hearingTime:clock,room:room,plaintiffs:plaintiffs,
        defendants:defendants,participantsComplete:complete,plaintiffTotal:total("plaintiff_total",plaintiffs.count),
        defendantTotal:total("defendant_total",defendants.count))
}

private func safeText(_ value:String,nonempty:Bool) -> Bool {
    value.unicodeScalars.count<=512 && (!nonempty || !value.isEmpty) &&
    value==value.trimmingCharacters(in:.whitespacesAndNewlines) &&
    !value.unicodeScalars.contains {
        let n=$0.value
        return n<32 || n==127 || (0x202a...0x202e).contains(n) || (0x2066...0x2069).contains(n)
    }
}

/// Foundation may collapse duplicate object keys. A bounded structural scan
/// rejects duplicates (including escaped spellings) before JSONSerialization.
private struct UniqueJSONKeys {
    let bytes:[UInt8]
    var pos=0
    mutating func scan() throws {
        try value(depth:0);space()
        guard pos==bytes.count else { throw EphemeralLanWireError.invalidResponse }
    }
    mutating func space() {
        while pos<bytes.count && [9,10,13,32].contains(bytes[pos]) {pos+=1}
    }
    mutating func take(_ byte:UInt8) -> Bool {
        space()
        guard pos<bytes.count,bytes[pos]==byte else {return false}
        pos+=1;return true
    }
    mutating func string(decode:Bool) throws -> String? {
        space();let start=pos
        guard take(34) else { throw EphemeralLanWireError.invalidResponse }
        while pos<bytes.count {
            let b=bytes[pos];pos+=1
            if b==34 {
                if !decode {return nil}
                guard let decoded=try JSONSerialization.jsonObject(with:Data(bytes[start..<pos]),options:.fragmentsAllowed) as? String
                else {throw EphemeralLanWireError.invalidResponse}
                return decoded
            }
            if b==92 {guard pos<bytes.count else {throw EphemeralLanWireError.invalidResponse};pos+=1}
            else if b<32 {throw EphemeralLanWireError.invalidResponse}
        }
        throw EphemeralLanWireError.invalidResponse
    }
    mutating func value(depth:Int) throws {
        guard depth<=64 else {throw EphemeralLanWireError.invalidResponse}
        space()
        guard pos<bytes.count else {throw EphemeralLanWireError.invalidResponse}
        switch bytes[pos] {
        case 123:
            pos+=1;var keys=Set<String>()
            if take(125) {return}
            repeat {
                guard let key=try string(decode:true),keys.insert(key).inserted,take(58) else {
                    throw EphemeralLanWireError.invalidResponse
                }
                try value(depth:depth+1)
                if take(125) {return}
            } while take(44)
            throw EphemeralLanWireError.invalidResponse
        case 91:
            pos+=1
            if take(93) {return}
            repeat {
                try value(depth:depth+1)
                if take(93) {return}
            } while take(44)
            throw EphemeralLanWireError.invalidResponse
        case 34: _=try string(decode:false)
        default:
            let start=pos
            while pos<bytes.count && ![9,10,13,32,44,58,91,93,123,125].contains(bytes[pos]) {pos+=1}
            guard pos>start else {throw EphemeralLanWireError.invalidResponse}
        }
    }
}

private func strictObject(_ data:Data) throws -> [String:Any] {
    var scanner=UniqueJSONKeys(bytes:Array(data))
    try scanner.scan()
    guard let obj=try JSONSerialization.jsonObject(with:data) as? [String:Any] else {throw EphemeralLanWireError.invalidResponse}
    return obj
}
