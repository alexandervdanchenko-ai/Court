import Foundation

/// Strict public court-card URL policy mirroring Android PublicMonitorLink.
/// This does not open a browser or fetch a page; callers still need explicit
/// consent and an authenticated local scope for import/sync.
public enum PublicCaseLink {
    private static let uuid="[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
    private static let uid="[0-9]{2}[A-Z]{2}[0-9]{4}-[0-9]{2}-[0-9]{4}-[0-9]{6}-[0-9]{2}"
    private static let slug="[a-z0-9-]{1,64}"
    private static let privateHosts:Set<String> = ["ej","ej2","lk","login","auth","esia","ejustice","cabinet"]
    private static let mosSearchKeys:Set<String> = ["participant","courtAlias","caseNumber","back"]

    private static func matches(_ value:String,_ pattern:String) -> Bool {
        value.range(of:"^(?:"+pattern+")$",options:.regularExpression) == (value.startIndex..<value.endIndex)
    }

    public static func validRef(_ raw:String) -> Bool {
        matches(raw,"[a-f0-9]{64}")
    }

    public static func validUid(_ raw:String?) -> Bool {
        raw.map { matches($0,uid) } ?? true
    }

    /// Imported/broadcast links must already be canonical public case URLs.
    /// Reject all non-HTTPS, redirects, credentials, ports, fragments and
    /// unrecognized hosts/path/query combinations, before URL construction.
    public static func canonical(_ raw:String) -> String? {
        guard (1...512).contains(raw.utf8.count),
              raw.utf8.allSatisfy({ (33...126).contains($0) }),
              !raw.contains("%"),!raw.contains("\\"),!raw.contains("#"),!raw.contains("@"),
              let boundary=raw.range(of:"://"),
              raw[..<boundary.lowerBound].lowercased()=="https" else { return nil }
        let tail=raw[boundary.upperBound...]
        guard let slash=tail.firstIndex(of:"/") else { return nil }
        let host=String(tail[..<slash]).lowercased()
        let parts=tail[slash...].split(separator:"?",maxSplits:1,omittingEmptySubsequences:false)
        let path=String(parts[0])
        let query=parts.count==2 ? String(parts[1]) : nil
        let allowed:Bool
        switch host {
        case "kad.arbitr.ru":
            allowed=query==nil && matches(path,"/Card/"+uuid)
        case "mos-gorsud.ru","www.mos-gorsud.ru":
            allowed=query==nil && matches(path,"(?:(?:/(?:rs|ms)/"+slug+")|/mgs)/services/cases/"+slug+"/details/"+uuid)
        case "vsrf.ru","www.vsrf.ru":
            allowed=query==nil && matches(path,"/lk/practice/claims/(?:"+uuid+"|[0-9]{1,20}(?:-[0-9]{1,20}){0,3})")
        default:
            guard host.hasSuffix(".sudrf.ru") else { return nil }
            let prefix=String(host.dropLast(".sudrf.ru".count))
            let labels=prefix.split(separator:".",omittingEmptySubsequences:false).map(String.init)
            allowed = !labels.isEmpty && labels.allSatisfy {
                matches($0,"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?") && !privateHosts.contains($0)
            } && path=="/modules.php" && validSudrfQuery(query)
        }
        guard allowed else { return nil }
        return "https://"+host+path+(query.map { "?"+$0 } ?? "")
    }

    private static func validSudrfQuery(_ query:String?) -> Bool {
        guard let query=query else { return false }
        let fields=query.split(separator:"&",omittingEmptySubsequences:false)
        guard (3...12).contains(fields.count) else { return false }
        var values=[String:String]()
        for field in fields {
            let parts=field.split(separator:"=",maxSplits:1,omittingEmptySubsequences:false)
            guard parts.count==2,!parts[0].isEmpty,!parts[1].isEmpty,
                  values[String(parts[0])]==nil else { return false }
            values[String(parts[0])]=String(parts[1])
        }
        guard values["name"]=="sud_delo",values["name_op"]=="case",
              !(values["delo_id"] != nil && values["_deloId"] != nil),
              !(values["new"] != nil && values["_new"] != nil),
              ["case_id","case_uid","_uid"].filter({ values[$0] != nil }).count==1 else { return false }
        return values.allSatisfy { key,value in
            switch key {
            case "name","name_op": return true
            case "case_id": return matches(value,"[0-9]{1,20}") && value.contains(where:{ $0 != "0" })
            case "case_uid","_uid": return matches(value,uuid) || matches(value,uid)
            case "delo_id","_deloId","srv_num": return matches(value,"[0-9]{1,10}") && value.contains(where:{ $0 != "0" })
            case "new","_new": return matches(value,"[0-9]{1,10}")
            case "_hideJudge": return value=="0" || value=="1"
            default: return false
            }
        }
    }

    /// Explicit paste may contain search context that is not part of the
    /// Mosgorsud card identity. Drop only known context keys; their raw values
    /// are never decoded, returned, persisted or sent to the court.
    public static func fromManualPaste(_ raw:String) -> String? {
        guard raw.utf8.count<=4096 else { return nil }
        var value=raw.trimmingCharacters(in:.whitespacesAndNewlines)
        // Pasted historical http links can be upgraded only if the resulting
        // HTTPS destination passes the same official public-card policy.
        if value.lowercased().hasPrefix("http://") {
            value="https://"+String(value.dropFirst(7))
        }
        if let safe=canonical(value) { return safe }
        guard value.utf8.count<=4096,
              !value.unicodeScalars.contains(where:{ $0.value<32 || $0.value==127 }),
              !value.contains("#"),!value.contains("\\"),
              let queryAt=value.firstIndex(of:"?"),
              let safe=canonical(String(value[..<queryAt])),
              safe.hasPrefix("https://mos-gorsud.ru/") || safe.hasPrefix("https://www.mos-gorsud.ru/") else { return nil }
        let context=value[value.index(after:queryAt)...]
        var seen=Set<String>()
        for field in context.split(separator:"&",omittingEmptySubsequences:false) {
            let parts=field.split(separator:"=",maxSplits:1,omittingEmptySubsequences:false)
            guard parts.count==2,mosSearchKeys.contains(String(parts[0])),
                  seen.insert(String(parts[0])).inserted else { return nil }
        }
        guard !seen.isEmpty else { return nil }
        return safe
    }
}

/// In-memory manual registry primitive, not connected to network or storage.
/// Duplicate canonical links are harmless. No case-count tariff cap is used;
/// import batches are bounded by byte budget, not by the number of cases.
/// The revision is opaque and local to this value, not a server cursor.
public struct PublicCaseLinkRegistry: CustomStringConvertible, CustomDebugStringConvertible {
    public private(set) var links:[String]=[]
    private var revision=UUID()
    public init() {}
    public var description:String { "PublicCaseLinkRegistry(redacted)" }
    public var debugDescription:String { description }

    public struct ImportResult:Equatable {
        public let added:Int
        public let duplicates:Int
        public let rejected:Int
        public let tooLarge:Bool
    }

    /// Preview only canonical accepted additions and counts. Do not retain
    /// the pasted search context, rejected text, or a full alternate registry.
    public struct ManualImportPreview: CustomStringConvertible, CustomDebugStringConvertible {
        fileprivate let baseRevision:UUID
        public let additions:[String]
        public let report:ImportResult
        public var description:String { "ManualImportPreview(redacted)" }
        public var debugDescription:String { description }
    }

    public func previewManualImport(_ text:String) -> ManualImportPreview {
        guard text.utf8.count<=4*1024*1024 else {
            return ManualImportPreview(baseRevision:revision,additions:[],
                report:ImportResult(added:0,duplicates:0,rejected:0,tooLarge:true))
        }
        var known=Set(links)
        var additions=[String]()
        var duplicates=0,rejected=0
        for line in text.split(whereSeparator:{ $0.isNewline }) {
            guard !String(line).trimmingCharacters(in:.whitespacesAndNewlines).isEmpty else { continue }
            guard let safe=PublicCaseLink.fromManualPaste(String(line)) else {
                rejected+=1
                continue
            }
            guard known.insert(safe).inserted else { duplicates+=1; continue }
            additions.append(safe)
        }
        return ManualImportPreview(baseRevision:revision,additions:additions,
            report:ImportResult(added:additions.count,duplicates:duplicates,rejected:rejected,tooLarge:false))
    }

    /// Only a new explicit confirmation against the same registry version
    /// can commit. A stale/declined/oversized preview does not change anything.
    /// No merge, server revision, deletion or fetch is implied.
    public mutating func commitManualImport(_ preview:ManualImportPreview,confirmed:Bool) -> ImportResult? {
        guard confirmed,preview.baseRevision==revision,!preview.report.tooLarge else { return nil }
        if !preview.additions.isEmpty {
            links.append(contentsOf:preview.additions)
            revision=UUID()
        }
        return preview.report
    }

    /// Compatibility for existing explicit one-step callers. The safer
    /// two-phase UI path previews then confirms the exact additions.
    public mutating func importManual(_ text:String) -> ImportResult {
        let preview=previewManualImport(text)
        return commitManualImport(preview,confirmed:true) ?? preview.report
    }

    public mutating func remove(_ canonical:String) {
        let before=links.count
        links.removeAll { $0==canonical }
        if links.count != before { revision=UUID() }
    }

    /// Local-format bytes only; the caller owns any encrypted persistence.
    /// No server/account/device cursor or mutable preview revision is stored.
    public static let maxSnapshotBytes=32*1024*1024
    public enum SnapshotError:Error,Equatable {
        case confirmationRequired, invalid, tooLarge
    }
    private struct LocalSnapshot:Codable {
        let version:Int
        let links:[String]
    }

    /// Export the exact ordered local list without raw paste or observations.
    /// The returned data is plaintext in memory, not a file or wire format.
    public func exportSnapshot() throws -> Data {
        try Self.encodeSnapshot(LocalSnapshot(version:1,links:links))
    }

    /// Atomic replacement on explicit local restore. Revoke all old preview
    /// decisions even when the new list is equal to the old list.
    public mutating func restoreSnapshot(_ data:Data,confirmed:Bool) throws {
        guard confirmed else { throw SnapshotError.confirmationRequired }
        guard !data.isEmpty else { throw SnapshotError.invalid }
        guard data.count<=Self.maxSnapshotBytes else { throw SnapshotError.tooLarge }
        let decoded:LocalSnapshot
        do {
            decoded=try JSONDecoder().decode(LocalSnapshot.self,from:data)
        } catch { throw SnapshotError.invalid }
        // A local exporter is the only supported producer. Exact canonical
        // encoding rejects duplicate/unknown JSON keys, extra whitespace,
        // lossy coercion and alternate encodings that a decoder may accept.
        guard try Self.encodeSnapshot(decoded)==data else { throw SnapshotError.invalid }
        links=decoded.links
        revision=UUID()
    }

    private static func encodeSnapshot(_ snapshot:LocalSnapshot) throws -> Data {
        guard snapshot.version==1 else { throw SnapshotError.invalid }
        var seen=Set<String>()
        // Canonical URL syntax is ASCII without JSON-escaped characters;
        // compute byte bound before allocating the encoded snapshot. This is
        // an export size budget, never a cap on registered case count.
        var size=#"{"links":[],"version":1}"#.utf8.count
        for link in snapshot.links {
            guard PublicCaseLink.canonical(link)==link,seen.insert(link).inserted else { throw SnapshotError.invalid }
            let extra=link.utf8.count+2+(seen.count>1 ? 1:0)
            guard size<=maxSnapshotBytes-extra else { throw SnapshotError.tooLarge }
            size+=extra
        }
        let encoder=JSONEncoder()
        encoder.outputFormatting=[.sortedKeys,.withoutEscapingSlashes]
        let bytes:Data
        do { bytes=try encoder.encode(snapshot) }
        catch { throw SnapshotError.invalid }
        guard bytes.count<=maxSnapshotBytes else { throw SnapshotError.tooLarge }
        return bytes
    }
}

/// Local-only owner for the manual link list UI. It has no PC snapshot input,
/// account, observation, storage or transport. Only canonical preview data
/// survives a prepare call; a cancel or confirmation consumes that decision.
public struct LocalManualLinkListFlow: CustomStringConvertible, CustomDebugStringConvertible {
    private var registry=PublicCaseLinkRegistry()
    public private(set) var pending:PublicCaseLinkRegistry.ManualImportPreview?
    public var links:[String] { registry.links }
    public init() {}
    public var description:String { "LocalManualLinkListFlow(redacted)" }
    public var debugDescription:String { description }

    public mutating func prepare(_ pasted:String) {
        pending=registry.previewManualImport(pasted)
    }

    public mutating func cancel() {
        pending=nil
    }

    public mutating func confirm() -> PublicCaseLinkRegistry.ImportResult? {
        guard let preview=pending else { return nil }
        pending=nil
        return registry.commitManualImport(preview,confirmed:true)
    }
}
