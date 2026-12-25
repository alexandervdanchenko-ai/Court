import Foundation

/// Local explicit paste normalization only. The existing page/1 receiver's
/// canonical wire predicate is the sole output membership authority. Canonical
/// membership is NOT permission to request or navigate a public court URL.
public enum PublicCaseLink {
    private static let uid="[0-9]{2}[A-Z]{2}[0-9]{4}-[0-9]{2}-[0-9]{4}-[0-9]{6}-[0-9]{2}"
    private static let privateHosts:Set<String> = ["ej","ej2","lk","login","auth","esia","ejustice","cabinet"]
    private static let mosSearchKeys:Set<String> = ["participant","courtAlias","caseNumber","back"]

    private static func matches(_ value:String,_ pattern:String) -> Bool {
        value.range(of:"^(?:"+pattern+")$",options:.regularExpression) == (value.startIndex..<value.endIndex)
    }
    // An observed court UID is a fact, not a URL selector or wire alias.
    public static func validUid(_ raw:String?) -> Bool { raw.map { matches($0,uid) } ?? true }

    public static func canonical(_ raw:String) -> String? {
        guard (1...4096).contains(raw.utf8.count), raw.utf8.allSatisfy({ (33...126).contains($0) }),
              !raw.contains("%"),!raw.contains("\\"),!raw.contains("#"),!raw.contains("@"),
              raw.lowercased().hasPrefix("https://") else { return nil }
        let tail=raw.dropFirst(8)
        guard let slash=tail.firstIndex(of:"/") else { return nil }
        let host=String(tail[..<slash]).lowercased()
        let parts=tail[slash...].split(separator:"?",maxSplits:1,omittingEmptySubsequences:false)
        let path=String(parts[0]), query=parts.count==2 ? String(parts[1]) : nil
        let candidate:String
        switch host {
        case "kad.arbitr.ru":
            // UUID letter case normalization only; final exact path is checked below.
            guard query==nil,path.hasPrefix("/Card/") else { return nil }
            candidate="https://kad.arbitr.ru/Card/"+path.dropFirst(6).lowercased()
        case "mos-gorsud.ru","www.mos-gorsud.ru","m.mos-gorsud.ru":
            guard query==nil else { return nil }
            candidate="https://www.mos-gorsud.ru"+(path.hasSuffix("/") ? String(path.dropLast()) : path)
        case "vsrf.ru","www.vsrf.ru":
            guard query==nil else { return nil }
            candidate="https://www.vsrf.ru"+(path.hasSuffix("/") ? String(path.dropLast()) : path)
        default:
            guard host.hasSuffix(".sudrf.ru"),path=="/modules.php",let query=query,
                  !host.split(separator:".").contains(where:{ privateHosts.contains(String($0)) }) else { return nil }
            // Mirror the known server-local defaults and sorted query form;
            // never discard an unknown selector. Final wire predicate checks it.
            var fields=[String:String]()
            for field in query.split(separator:"&",omittingEmptySubsequences:false) {
                let pair=field.split(separator:"=",maxSplits:1,omittingEmptySubsequences:false)
                guard pair.count==2,!pair[0].isEmpty,!pair[1].isEmpty,
                      fields[String(pair[0])]==nil else { return nil }
                fields[String(pair[0])]=String(pair[1])
            }
            if fields["name"]==nil { fields["name"]="sud_delo" }
            if fields["srv_num"]==nil { fields["srv_num"]="1" }
            let sorted=fields.keys.sorted().map { $0+"="+(fields[$0] ?? "") }.joined(separator:"&")
            candidate="https://"+host+path+"?"+sorted
        }
        return SharedLinkPageReceiver.canonicalWireLink(candidate) ? candidate : nil
    }

    /// Explicit paste may contain MGS search context not part of the card
    /// identity. Drop only known context keys; raw values are never decoded,
    /// returned, stored or sent to the court. No other source strips a query.
    public static func fromManualPaste(_ raw:String) -> String? {
        guard raw.utf8.count<=4096 else { return nil }
        var value=raw.trimmingCharacters(in:.whitespacesAndNewlines)
        if value.lowercased().hasPrefix("http://") { value="https://"+String(value.dropFirst(7)) }
        if let safe=canonical(value) { return safe }
        guard !value.unicodeScalars.contains(where:{ $0.value<32 || $0.value==127 }),
              !value.contains("#"),!value.contains("\\"),let queryAt=value.firstIndex(of:"?"),
              let safe=canonical(String(value[..<queryAt])),safe.hasPrefix("https://www.mos-gorsud.ru/") else { return nil }
        let context=value[value.index(after:queryAt)...]
        var seen=Set<String>()
        for field in context.split(separator:"&",omittingEmptySubsequences:false) {
            let pair=field.split(separator:"=",maxSplits:1,omittingEmptySubsequences:false)
            guard pair.count==2,mosSearchKeys.contains(String(pair[0])),seen.insert(String(pair[0])).inserted else { return nil }
        }
        return seen.isEmpty ? nil : safe
    }
}

/// In-memory manual registry primitive, not connected to network or storage.
/// Duplicate canonical links are harmless. No case-count tariff cap is used;
/// import batches are bounded by byte budget, not by the number of cases.
public struct PublicCaseLinkRegistry {
    public private(set) var links:[String]=[]
    public init() {}

    public struct ImportResult:Equatable {
        public let added:Int
        public let duplicates:Int
        public let rejected:Int
        public let tooLarge:Bool
    }

    public mutating func importManual(_ text:String) -> ImportResult {
        guard text.utf8.count<=4*1024*1024 else {
            return ImportResult(added:0,duplicates:0,rejected:0,tooLarge:true)
        }
        var known=Set(links)
        var added=0,duplicates=0,rejected=0
        for line in text.split(whereSeparator:{ $0.isNewline }) {
            guard !String(line).trimmingCharacters(in:.whitespacesAndNewlines).isEmpty else { continue }
            guard let safe=PublicCaseLink.fromManualPaste(String(line)) else {
                rejected+=1
                continue
            }
            guard known.insert(safe).inserted else { duplicates+=1; continue }
            links.append(safe); added+=1
        }
        return ImportResult(added:added,duplicates:duplicates,rejected:rejected,tooLarge:false)
    }

    public mutating func removeManually(_ canonical:String) {
        links.removeAll { $0==canonical }
    }
}
