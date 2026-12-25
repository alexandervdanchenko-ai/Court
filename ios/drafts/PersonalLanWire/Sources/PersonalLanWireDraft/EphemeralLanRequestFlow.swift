import Foundation
import CourtPublicCore

/// Internal, pure request contract. Not a network client. Only the future
/// package-owned adapter may materialize headers after setting up strict,
/// pre-send TLS authentication for the expected peer. Do not log plans.
struct EphemeralLanRequestPlan: CustomStringConvertible, CustomDebugStringConvertible {
    enum Kind: Equatable { case pair, snapshot }
    let id:UUID
    let generation:UUID
    let kind:Kind
    let url:URL
    let pin:String
    private let device:String
    private let token:String
    private let schema:Int
    var description:String { "EphemeralLanRequestPlan(redacted)" }
    var debugDescription:String { description }

    init(id:UUID,generation:UUID,kind:Kind,url:URL,pin:String,device:String,token:String,schema:Int) {
        self.id=id; self.generation=generation; self.kind=kind; self.url=url; self.pin=pin
        self.device=device; self.token=token; self.schema=schema
    }

    var method:String { kind == .pair ? "POST" : "GET" }
    var body:Data { Data() }
    // Exact server contract; there is no arbitrary header/path/query input.
    func headersForPinnedAdapter() -> [String:String] {
        ["Authorization":"Bearer "+token,
         "X-CourtMon-Install-Id":device,
         "X-CourtMon-Snapshot-Schema":String(schema),
         "Content-Length":"0",
         "Accept":"application/json",
         "Cache-Control":"no-store"]
    }
}

/// Evidence supplied only by the future native adapter, never by webpage
/// text. A boolean is not a TLS implementation: native trust evaluation and
/// pin matching must happen before any credential can be sent.
struct EphemeralLanResponseEvidence: CustomStringConvertible, CustomDebugStringConvertible {
    let requestID:UUID
    let generation:UUID
    let effectiveURL:URL
    let wasRedirected:Bool
    let authenticatedPeer:Bool
    let peerSPKI:String
    let status:Int
    let contentType:String
    let body:Data
    var description:String { "EphemeralLanResponseEvidence(redacted)" }
    var debugDescription:String { description }
}

enum EphemeralLanFlowError: Error, Equatable {
    case inactive, busy, rateLimited, reusedInvite, staleResponse, accessDenied, unavailable, invalidResponse
    case cancelled, deadlineNotReached
}

/// Closed failure categories; no raw transport errors, host or retry URL.
enum EphemeralLanTransportFailure: Equatable {
    case unavailable, deadline, cancelled, peerAuthenticationFailed
}

/// A transient decision only, not a command, transport or durable grant.
/// The future single foreground owner may consume it synchronously at the
/// actual tap. Never retain, serialize or log the destination.
struct EphemeralLanOfficialCardAction: CustomStringConvertible, CustomDebugStringConvertible {
    let destination:URL
    var description:String { "EphemeralLanOfficialCardAction(redacted)" }
    var debugDescription:String { description }
}

enum EphemeralLanOfficialCardActionError: Error, Equatable {
    case userTapRequired, linkUnavailable
}

enum EphemeralLanFlowResult: CustomStringConvertible, CustomDebugStringConvertible {
    case paired
    case snapshot(EphemeralLanSnapshot)
    var description:String { "EphemeralLanFlowResult(redacted)" }
    var debugDescription:String { description }
}

/// One in-memory foreground owner; no discovery, persistence, network calls,
/// automatic retries or callbacks. Native transport must cancel the old task
/// when generation changes and stream with the limits below before buffering.
struct EphemeralLanRequestFlow: CustomStringConvertible, CustomDebugStringConvertible {
    private struct Pending {
        let plan:EphemeralLanRequestPlan
        let started:TimeInterval
        let invite:EphemeralLanInvite?
        let details:Bool
    }
    private var generation=UUID()
    private var pending:Pending?
    private var session:EphemeralLanSession?
    private var usedInvites=Set<String>()
    private var lastPair:TimeInterval?
    private var lastSnapshot:TimeInterval?
    private var lastObservedUptime:TimeInterval?
    private static let minimumInterval:TimeInterval=5
    private static let requestTimeout:TimeInterval=15
    static let maxPairBytes=1024
    static let maxSnapshotBytes=6*1024*1024
    var description:String { "EphemeralLanRequestFlow(redacted)" }
    var debugDescription:String { description }

    init() {}

    private mutating func observe(_ uptime:TimeInterval) -> Bool {
        guard uptime.isFinite,uptime>=0,lastObservedUptime.map({ uptime >= $0 }) ?? true else { return false }
        lastObservedUptime=uptime
        return true
    }

    private func allowed(_ uptime:TimeInterval,after previous:TimeInterval?) -> Bool {
        guard uptime.isFinite,uptime>=0 else { return false }
        return previous.map { uptime >= $0 && uptime-$0 >= Self.minimumInterval } ?? true
    }

    mutating func beginPair(_ invite:EphemeralLanInvite,consented:Bool,publicDetails:Bool,
                            uptime:TimeInterval,foreground:Bool) throws -> EphemeralLanRequestPlan {
        guard foreground else { suspend(); throw EphemeralLanFlowError.inactive }
        guard consented,session==nil else { throw EphemeralLanFlowError.inactive }
        guard pending==nil else { throw EphemeralLanFlowError.busy }
        guard observe(uptime) else { disconnect(); throw EphemeralLanFlowError.unavailable }
        guard allowed(uptime,after:lastPair) else { throw EphemeralLanFlowError.rateLimited }
        // Device is a new random identifier in every PC invitation. Do not
        // retry an invitation whose claim could already have been consumed.
        let key=invite.origin.absoluteString+"|"+invite.node+"|"+invite.device+"|"+invite.spkiSHA256
        guard usedInvites.count<64,usedInvites.insert(key).inserted else { throw EphemeralLanFlowError.reusedInvite }
        let plan=invite.pairingPlan(id:UUID(),generation:generation)
        pending=Pending(plan:plan,started:uptime,invite:invite,details:publicDetails)
        lastPair=uptime
        return plan
    }

    mutating func beginSnapshot(uptime:TimeInterval,foreground:Bool) throws -> EphemeralLanRequestPlan {
        guard foreground else { suspend(); throw EphemeralLanFlowError.inactive }
        guard var current=session else { throw EphemeralLanFlowError.inactive }
        guard pending==nil else { throw EphemeralLanFlowError.busy }
        guard observe(uptime) else { disconnect(); throw EphemeralLanFlowError.unavailable }
        guard allowed(uptime,after:lastSnapshot) else { throw EphemeralLanFlowError.rateLimited }
        // No old data while the next authorization is in progress.
        current.invalidatePresentation()
        session=current
        let plan=try current.snapshotPlan(id:UUID(),generation:generation)
        pending=Pending(plan:plan,started:uptime,invite:nil,details:false)
        lastSnapshot=uptime
        return plan
    }

    mutating func suspend() {
        // Stale replies cannot consume a new operation after a foreground
        // transition, cancel, account handoff or disconnect.
        generation=UUID()
        pending=nil
        session?.invalidatePresentation()
    }

    mutating func disconnect() {
        suspend()
        session?.revoke()
        session=nil
        // Keep used invitation IDs and rate limits until this flow is discarded.
    }

    /// One terminal callback when no HTTP response can be supplied. The
    /// adapter owns the timer/task cancellation. This produces no retry plan:
    /// ordinary failures require explicit foreground action; TLS failures
    /// require a fresh invitation. A premature timer cannot consume a task.
    mutating func fail(requestID:UUID,generation failureGeneration:UUID,
                       reason:EphemeralLanTransportFailure,uptime:TimeInterval,
                       foreground:Bool) throws -> EphemeralLanFlowError {
        guard let active=pending,failureGeneration==generation,requestID==active.plan.id,
              active.plan.generation==generation else { throw EphemeralLanFlowError.staleResponse }
        guard observe(uptime),uptime>=active.started else {
            disconnect()
            return .unavailable
        }
        // Terminal authentication failures revoke even if the current
        // foreground changed. Stale callbacks above cannot revoke new work.
        if reason == .peerAuthenticationFailed {
            disconnect()
            return .invalidResponse
        }
        guard foreground else {
            suspend()
            return .inactive
        }
        if reason == .deadline,uptime-active.started<Self.requestTimeout {
            throw EphemeralLanFlowError.deadlineNotReached
        }
        // Retain a paired session only for explicit same-peer retry. Rotate
        // generation, clear pending + presentation; invitation/rate history
        // survives. No stored case data or fallback route is exposed.
        suspend()
        return reason == .cancelled ? .cancelled : .unavailable
    }

    mutating func accept(_ evidence:EphemeralLanResponseEvidence,now:Int64,
                         uptime:TimeInterval,foreground:Bool) throws -> EphemeralLanFlowResult {
        guard let active=pending,evidence.generation==generation,evidence.requestID==active.plan.id,
              active.plan.generation==generation else { throw EphemeralLanFlowError.staleResponse }
        if !foreground {
            suspend()
            throw EphemeralLanFlowError.inactive
        }
        pending=nil
        guard observe(uptime),uptime>=active.started else {
            disconnect()
            throw EphemeralLanFlowError.unavailable
        }
        guard uptime-active.started<=Self.requestTimeout else {
            // A slow response is never current.
            session?.invalidatePresentation()
            throw EphemeralLanFlowError.unavailable
        }
        guard evidence.authenticatedPeer,!evidence.wasRedirected,evidence.effectiveURL.absoluteString==active.plan.url.absoluteString,
              evidence.peerSPKI==active.plan.pin else {
            disconnect()
            throw EphemeralLanFlowError.invalidResponse
        }
        if evidence.status==401 || evidence.status==403 {
            disconnect()
            throw EphemeralLanFlowError.accessDenied
        }
        if evidence.status==422 || evidence.status==503 {
            session?.invalidatePresentation()
            throw EphemeralLanFlowError.unavailable
        }
        guard evidence.status==200,evidence.contentType.lowercased()=="application/json",
              !evidence.body.isEmpty,evidence.body.count<=(active.plan.kind == .pair ? Self.maxPairBytes : Self.maxSnapshotBytes)
        else {
            session?.invalidatePresentation()
            throw EphemeralLanFlowError.invalidResponse
        }
        if active.plan.kind == .pair {
            guard let invite=active.invite,session==nil else { throw EphemeralLanFlowError.invalidResponse }
            // Claim never retries after an uncertain result. New QR is needed.
            session=try invite.claimed(response:evidence.body,consented:true,publicDetails:active.details)
            return .paired
        }
        guard var current=session else { throw EphemeralLanFlowError.inactive }
        do {
            let snapshot=try current.decode(evidence.body,now:now,uptime:uptime,
                                            requestElapsed:uptime-active.started)
            session=current
            return .snapshot(snapshot)
        } catch EphemeralLanWireError.accessDenied {
            disconnect()
            throw EphemeralLanFlowError.accessDenied
        } catch {
            session=current
            throw error
        }
    }

    mutating func presentation(at index:Int,in snapshot:EphemeralLanSnapshot,now:Int64,
                               uptime:TimeInterval,foreground:Bool) throws -> EphemeralLanPublicCardPresentation {
        guard foreground,var current=session else {
            suspend()
            throw EphemeralLanFlowError.inactive
        }
        guard observe(uptime) else { disconnect(); throw EphemeralLanFlowError.unavailable }
        defer { session=current }
        return try current.presentation(at:index,in:snapshot,now:now,uptime:uptime,foreground:foreground)
    }

    /// Future calendar view uses the same foreground snapshot lease as a
    /// case card. No calendar data while an authorization/refresh is pending.
    mutating func calendar(in snapshot:EphemeralLanSnapshot,fromDay:String,throughDay:String,
                           now:Int64,uptime:TimeInterval,foreground:Bool) throws -> EphemeralLanCalendarPresentation {
        guard foreground,var current=session else {
            suspend()
            throw EphemeralLanFlowError.inactive
        }
        guard pending==nil else { throw EphemeralLanFlowError.busy }
        guard observe(uptime) else { disconnect(); throw EphemeralLanFlowError.unavailable }
        defer { session=current }
        return try current.calendar(in:snapshot,fromDay:fromDay,throughDay:throughDay,
                                    now:now,uptime:uptime,foreground:foreground)
    }

    /// Resolve again at the actual explicit tap through the live lease.
    /// No arbitrary destination, cached view, raw case URL or preview input.
    /// No system/browser action is performed by this pure contract.
    mutating func officialCardAction(at index:Int,in snapshot:EphemeralLanSnapshot,
                                     now:Int64,uptime:TimeInterval,foreground:Bool,
                                     explicitUserTap:Bool) throws -> EphemeralLanOfficialCardAction {
        guard foreground else {
            suspend()
            throw EphemeralLanFlowError.inactive
        }
        guard explicitUserTap else { throw EphemeralLanOfficialCardActionError.userTapRequired }
        guard pending==nil else { throw EphemeralLanFlowError.busy }
        let card=try presentation(at:index,in:snapshot,now:now,uptime:uptime,foreground:foreground)
        guard let destination=card.officialURL,
              PublicCaseLink.canonical(destination.absoluteString)==destination.absoluteString
        else { throw EphemeralLanOfficialCardActionError.linkUnavailable }
        return EphemeralLanOfficialCardAction(destination:destination)
    }
}
