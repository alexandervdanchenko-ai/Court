import CourtCore
import Foundation

public enum LocalRegistryError:Error {
    case invalid
}

/// In-memory fixture-only local public entry; no persistence or account data.
public struct LocalRegistryEntry:Equatable,Identifiable,Sendable {
    public let url:String
    public fileprivate(set) var identity:PublicCaseIdentity?
    public fileprivate(set) var lastGood:PublicObservation?
    public var id:String { url }
}

public struct LocalImportReport:Equatable,Sendable {
    public let added:Int
    public let duplicates:Int
    public let rejected:Int
    public let tooLarge:Bool
}

public struct LocalRegistryState:Equatable,Sendable {
    public let version:Int
    public private(set) var manualEnabled:Bool
    public private(set) var entries:[LocalRegistryEntry]

    public init() {
        version=1; manualEnabled=false; entries=[]
    }

    public mutating func setManualEnabled(_ enabled:Bool) {
        manualEnabled=enabled
    }

    public mutating func importManual(_ text:String)->LocalImportReport {
        var batch=PublicCaseLinkRegistry()
        let result=batch.importManual(text)
        if result.tooLarge {
            return LocalImportReport(added:0,duplicates:0,rejected:0,tooLarge:true)
        }
        var existing=Set(entries.map { $0.url })
        var added=0,duplicates=result.duplicates
        for safe in batch.links {
            // The local normalizer outputs the existing shared public-link
            // membership, never a new wire schema or fetch permission.
            let canonical=MosgorsudPublicParser.canonical(safe) ?? safe
            guard existing.insert(canonical).inserted else { duplicates+=1; continue }
            entries.append(LocalRegistryEntry(url:canonical,identity:nil,lastGood:nil))
            added+=1
        }
        return LocalImportReport(added:added,duplicates:duplicates,rejected:result.rejected,tooLarge:false)
    }

    /// An explicit local removal only; a server advisory delta cannot call this.
    public mutating func removeManually(_ url:String) {
        entries.removeAll { $0.url==url }
    }

    /// UI must explicitly confirm a fresh parser proposal; a mere paste
    /// never establishes case identity or creates a verified observation.
    public mutating func confirm(_ proposal:PublicObservation,for url:String) throws {
        guard manualEnabled,let index=entries.firstIndex(where:{ $0.url==url }),
              entries[index].identity==nil,proposal.identity.url==url,
              Self.valid(proposal) else { throw LocalRegistryError.invalid }
        entries[index].identity=proposal.identity
        entries[index].lastGood=proposal
    }

    /// Apply only successful checks for an explicitly confirmed identity.
    /// Failures never modify the stored entry or its last-good information.
    public mutating func apply(_ result:PublicCheckResult,for url:String) throws {
        guard manualEnabled,result.status == .verified || result.status == .unchanged,
              let index=entries.firstIndex(where:{ $0.url==url }),
              let identity=entries[index].identity,
              let observation=result.lastGood,observation.identity==identity,
              Self.valid(observation) else { throw LocalRegistryError.invalid }
        if let old=entries[index].lastGood {
            let keys=Set(observation.hearings.map { $0.key })
            guard (observation.checkedAt>old.checkedAt || observation==old),
                  old.hearings.allSatisfy({ keys.contains($0.key) }),
                  old.status.isEmpty || !observation.status.isEmpty,
                  old.result.isEmpty || !observation.result.isEmpty else { throw LocalRegistryError.invalid }
        }
        entries[index].lastGood=observation
    }

    private static func fullMatch(_ text:String,_ pattern:String)->Bool {
        text.range(of:pattern,options:.regularExpression)==(text.startIndex..<text.endIndex)
    }

    private static func valid(_ identity:PublicCaseIdentity)->Bool {
        MosgorsudPublicParser.canonical(identity.url)==identity.url &&
        fullMatch(identity.number,"[0-9а-яa-z]{1,5}[-/][0-9а-яa-z/-]{1,50}/[0-9]{4}") &&
        !identity.court.isEmpty && identity.court.utf8.count<=512 &&
        PublicCaseLink.validUid(identity.uid)
    }

    private static func valid(_ observation:PublicObservation)->Bool {
        guard valid(observation.identity),(1...4_102_444_800).contains(observation.checkedAt),
              !observation.status.isEmpty || !observation.result.isEmpty,
              observation.status.utf8.count<=512,observation.result.utf8.count<=512,
              observation.hearings.count<=4096 else { return false }
        var keys=Set<String>()
        return observation.hearings.allSatisfy { row in
            fullMatch(row.date,"[0-9]{4}-[0-9]{2}-[0-9]{2}") &&
            (row.time.map({ fullMatch($0,"(?:[01][0-9]|2[0-3]):[0-5][0-9]") }) ?? true) &&
            PersonalHearingDate.parse(row.date+(row.time.map { " "+$0 } ?? "")) != nil &&
            ["hearing","preliminary","conversation","interview","preparation","unknown"].contains(row.eventType) &&
            row.stage.utf8.count<=512 && row.room.utf8.count<=248 && row.result.utf8.count<=512 &&
            keys.insert(row.key).inserted
        }
    }

    public func validate() throws {
        guard version==1 else { throw LocalRegistryError.invalid }
        var seen=Set<String>()
        for entry in entries {
            guard PublicCaseLink.canonical(entry.url)==entry.url,
                  (MosgorsudPublicParser.canonical(entry.url) ?? entry.url)==entry.url,
                  seen.insert(entry.url).inserted else { throw LocalRegistryError.invalid }
            if let identity=entry.identity {
                guard Self.valid(identity),identity.url==entry.url,
                      let observation=entry.lastGood,observation.identity==identity,
                      Self.valid(observation) else { throw LocalRegistryError.invalid }
            } else if entry.lastGood != nil {
                throw LocalRegistryError.invalid
            }
        }
    }
}

