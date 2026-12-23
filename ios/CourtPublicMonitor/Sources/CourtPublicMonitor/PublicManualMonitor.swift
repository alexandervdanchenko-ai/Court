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

private final class NoPublicRedirect: NSObject,URLSessionTaskDelegate {
    func urlSession(_ session:URLSession,task:URLSessionTask,
                    willPerformHTTPRedirection response:HTTPURLResponse,newRequest request:URLRequest,
                    completionHandler:@escaping (URLRequest?)->Void) {
        completionHandler(nil)
    }

    // Public court requests cannot respond to HTTP/basic/client-credential
    // challenges. HTTPS server trust uses the normal system verification.
    func urlSession(_ session:URLSession,task:URLSessionTask,didReceive challenge:URLAuthenticationChallenge,
                    completionHandler:@escaping (URLSession.AuthChallengeDisposition,URLCredential?)->Void) {
        if challenge.protectionSpace.authenticationMethod==NSURLAuthenticationMethodServerTrust {
            completionHandler(.performDefaultHandling,nil)
        } else {
            completionHandler(.cancelAuthenticationChallenge,nil)
        }
    }
}

enum PublicDirectTransport {
    /// No shared cookies/cache/credentials, no redirects or background session.
    static func get(_ url:URL) async throws -> PublicHTTPResponse {
        guard MosgorsudPublicParser.canonical(url.absoluteString) != nil else {
            throw MonitorFailure.status(.unsupported)
        }
        try Task.checkCancellation()
        let config=URLSessionConfiguration.ephemeral
        config.urlCache=nil
        config.requestCachePolicy = .reloadIgnoringLocalCacheData
        config.httpCookieStorage=nil
        config.httpShouldSetCookies=false
        config.urlCredentialStorage=nil
        config.timeoutIntervalForRequest=8
        config.timeoutIntervalForResource=25
        let delegate=NoPublicRedirect()
        let session=URLSession(configuration:config,delegate:delegate,delegateQueue:nil)
        defer { session.invalidateAndCancel() }
        var request=URLRequest(url:url,cachePolicy:.reloadIgnoringLocalCacheData,timeoutInterval:8)
        request.httpMethod="GET"
        request.setValue("text/html,application/xhtml+xml",forHTTPHeaderField:"Accept")
        request.setValue("identity",forHTTPHeaderField:"Accept-Encoding")
        request.setValue("ru-RU,ru;q=0.9",forHTTPHeaderField:"Accept-Language")
        request.setValue("CourtMonitor public case monitor",forHTTPHeaderField:"User-Agent")
        request.setValue("no-store",forHTTPHeaderField:"Cache-Control")
        let (bytes,response)=try await session.bytes(for:request)
        guard let http=response as? HTTPURLResponse,http.url==url else {
            throw MonitorFailure.status(.identityMismatch)
        }
        guard http.statusCode==200 else {
            return PublicHTTPResponse(status:http.statusCode,finalURL:url,contentType:http.mimeType,
                                      data:Data(),location:http.value(forHTTPHeaderField:"Location"))
        }
        guard ["text/html","application/xhtml+xml"].contains(http.mimeType?.lowercased() ?? ""),
              http.expectedContentLength<=Int64(MosgorsudPublicParser.maxHTML),
              http.value(forHTTPHeaderField:"Content-Encoding").map({ $0.lowercased()=="identity" }) ?? true else {
            throw MonitorFailure.status(.partial)
        }
        var body=Data()
        for try await byte in bytes {
            try Task.checkCancellation()
            guard body.count<MosgorsudPublicParser.maxHTML else { throw MonitorFailure.status(.partial) }
            body.append(byte)
        }
        if http.expectedContentLength>=0,Int64(body.count) != http.expectedContentLength {
            throw MonitorFailure.status(.partial)
        }
        return PublicHTTPResponse(status:200,finalURL:url,contentType:http.mimeType,data:body)
    }
}

/// Independent explicit manual check. No background jobs, retries, PC or
/// relay dependency. A caller must grant opt-in and confirm the first identity.
public actor PublicManualMonitor {
    private let clock=ContinuousClock()
    private var nextAllowed:ContinuousClock.Instant?
    private var busy=false
    public init() {}

    public func check(url:String,enabled:Bool,expected:PublicCaseIdentity?=nil,
                      previous:PublicObservation?=nil) async -> PublicCheckResult {
        await check(url:url,enabled:enabled,expected:expected,previous:previous,
                    transport:PublicDirectTransport.get,now:Int64(Date().timeIntervalSince1970))
    }

    // Internal injected transport is reachable only by native fixture tests.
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
        if let old=old,now<old.checkedAt { return outcome(.partial) }
        busy=true
        var delay:Duration = .seconds(3)
        defer { busy=false; nextAllowed=clock.now.advanced(by:delay) }
        do {
            var response=try await transport(requestURL)
            guard response.finalURL==requestURL else { throw MonitorFailure.status(.identityMismatch) }
            if [301,302,307,308].contains(response.status) {
                // Exactly one public www/no-www alias of the same validated
                // card path; no credentials, external hosts or query changes.
                guard let location=response.location,
                      let target=URL(string:location,relativeTo:requestURL)?.absoluteURL,
                      target != requestURL,
                      MosgorsudPublicParser.canonical(target.absoluteString)==canonical,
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
