import CourtCore
import Foundation

public struct PublicHTTPResponse:Sendable {
    public let status:Int
    public let finalURL:URL
    public let contentType:String?
    public let data:Data
    public let location:String?
    public init(status:Int,finalURL:URL,contentType:String?,data:Data,location:String?=nil) {
        self.status=status; self.finalURL=finalURL; self.contentType=contentType
        self.data=data; self.location=location
    }
}

public typealias PublicCourtTransport = @Sendable (URL) async throws -> PublicHTTPResponse

/// Fixture-stage explicit manual check. No real transport, URLSession,
/// background job, retries, PC or relay dependency. The internal injected
/// closure supplies synthetic responses only in the current package tests.
public actor PublicManualMonitor {
    private let clock=ContinuousClock()
    private var nextAllowed:ContinuousClock.Instant?
    private var busy=false
    public init() {}

    // No default transport or public request method; native fixture tests only.
    func check(url:String,enabled:Bool,expected:PublicCaseIdentity?=nil,
               previous:PublicObservation?=nil,transport:PublicCourtTransport,
               now:Int64) async -> PublicCheckResult {
        let canonical=MosgorsudPublicParser.canonical(url)
        let old:PublicObservation?=previous.flatMap { p in
            expected==p.identity && canonical==p.identity.url ? p : nil
        }
        func outcome(_ status:PublicCheckStatus)->PublicCheckResult {
            PublicCheckResult(status:status,proposal:nil,lastGood:old)
        }
        guard enabled,let canonical=canonical,let requestURL=URL(string:canonical) else {
            return outcome(.unsupported)
        }
        if let expected=expected,expected.url != canonical { return outcome(.identityMismatch) }
        guard !Task.isCancelled else { return outcome(.cancelled) }
        guard !busy,nextAllowed.map({ clock.now >= $0 }) ?? true else { return outcome(.cooldown) }
        guard (1...4_102_444_800).contains(now) else { return outcome(.partial) }
        if let old=old,now<old.checkedAt { return outcome(.partial) }
        busy=true
        var delay:Duration = .seconds(3)
        defer { busy=false; nextAllowed=clock.now.advanced(by:delay) }
        do {
            var response=try await transport(requestURL)
            guard response.finalURL==requestURL else { throw MonitorFailure.status(.identityMismatch) }
            if [301,302,307,308].contains(response.status) {
                // Fixture redirect response only: at most one known same-card
                // www/no-www alias, no other origin or query changes.
                guard let location=response.location,
                      let target=URL(string:location,relativeTo:requestURL)?.absoluteURL,
                      target != requestURL,
                      MosgorsudPublicParser.canonical(target.absoluteString)==canonical,
                      ["www.mos-gorsud.ru","mos-gorsud.ru"].contains(target.host ?? ""),
                      target.host != requestURL.host else {
                    throw MonitorFailure.status(.identityMismatch)
                }
                try Task.checkCancellation()
                response=try await transport(target)
                guard response.finalURL==target,!(300...399).contains(response.status) else {
                    throw MonitorFailure.status(.identityMismatch)
                }
            }
            if [401,403,429].contains(response.status) { throw MonitorFailure.status(.manualRequired) }
            guard response.status==200 else { throw MonitorFailure.status(.unavailable) }
            guard ["text/html","application/xhtml+xml"].contains(response.contentType?.components(separatedBy:";")[0].trimmingCharacters(in:.whitespaces).lowercased() ?? "") else {
                throw MonitorFailure.status(.partial)
            }
            try Task.checkCancellation()
            let fresh=try MosgorsudPublicParser.parse(url:canonical,body:response.data,expected:expected,now:now)
            try Task.checkCancellation()
            if expected==nil {
                // No implicit binding or update based only on a pasted URL.
                return PublicCheckResult(status:.needsConfirmation,proposal:fresh,lastGood:nil)
            }
            if let old=old {
                let keys=Set(fresh.hearings.map { $0.key })
                // Conservative on partial pages. Never silently erase any
                // previously observed appointment on a missing row.
                guard old.hearings.allSatisfy({ keys.contains($0.key) }),
                      old.status.isEmpty || !fresh.status.isEmpty,
                      old.result.isEmpty || !fresh.result.isEmpty else {
                    throw MonitorFailure.status(.partial)
                }
                if old.status==fresh.status,old.result==fresh.result,old.hearings==fresh.hearings {
                    return PublicCheckResult(status:.unchanged,proposal:nil,lastGood:fresh)
                }
            }
            return PublicCheckResult(status:.verified,proposal:nil,lastGood:fresh)
        } catch is CancellationError {
            return outcome(.cancelled)
        } catch MonitorFailure.status(let status) {
            delay = .seconds(status == .manualRequired ? 60 : 15)
            return outcome(status)
        } catch {
            if Task.isCancelled { return outcome(.cancelled) }
            delay = .seconds(15)
            return outcome(.unavailable)
        }
    }
}
