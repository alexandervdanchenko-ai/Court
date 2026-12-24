"""Portable source/fixture audit only; native XCTest remains pending."""
from pathlib import Path
import json
from urllib.parse import parse_qs,urlsplit

ROOT=Path(__file__).parents[1]
DRAFT=ROOT/"ios/drafts/PersonalLanWire"
BASE=DRAFT/"Sources/PersonalLanWireDraft"

def test_exact_pc_route_scope_and_no_network_or_persistence():
    wire=(BASE/"EphemeralLanWire.swift").read_text(encoding="utf-8")
    flow=(BASE/"EphemeralLanRequestFlow.swift").read_text(encoding="utf-8")
    assert 'origin.absoluteString+"/api/personal/pair"' in wire
    assert '"/api/personal/snapshot?node_id="+invite.node+"&after=0"' in wire
    assert "schema:publicDetails ? 5 : 4" in wire
    assert '"Authorization":"Bearer "+token' in flow
    assert '"X-CourtMon-Install-Id":device' in flow
    assert '"X-CourtMon-Snapshot-Schema":String(schema)' in flow
    assert '"Content-Length":"0"' in flow and "var body:Data { Data() }" in flow
    assert "evidence.authenticatedPeer,!evidence.wasRedirected" in flow
    assert "evidence.effectiveURL.absoluteString==active.plan.url.absoluteString" in flow
    assert "evidence.peerSPKI==active.plan.pin" in flow
    assert "evidence.generation==generation,evidence.requestID==active.plan.id" in flow
    assert "uptime>=active.started" in flow and "uptime-active.started<=Self.requestTimeout" in flow
    assert "lastObservedUptime.map({ uptime >= $0 })" in flow and "guard observe(uptime)" in flow
    assert "requestElapsed:uptime-active.started" in flow
    assert "min(60,min(Double(until-now),Double(paid-now)))-requestElapsed" in wire
    assert "usedInvites.insert(key).inserted" in flow and "minimumInterval:TimeInterval=5" in flow
    assert "evidence.status==401 || evidence.status==403" in flow and "evidence.status==422 || evidence.status==503" in flow
    for forbidden in ("URLSession(", "SecTrust", "Keychain", "UserDefaults", "Task {", "print(", "import SwiftUI"):
        assert forbidden not in flow

def test_pc_fixture_route_inputs_and_written_native_xctests():
    f=json.loads((DRAFT/"Tests/PersonalLanWireTests/Fixtures/personal_lan_v5_synthetic.json").read_text(encoding="utf-8"))
    q={k:v[0] for k,v in parse_qs(urlsplit(f["code"]).query).items()}
    assert q["v"]=="4" and q["t"].startswith("pq1_")
    assert f["claim"]["token"].startswith("pl1_")
    assert f["plaintext4"]["node"]==f["plaintext5"]["node"]==q["n"]
    assert f["plaintext5"]["cases"][0]["details"]["room"]=="SYN_ROOM"
    s=(DRAFT/"Tests/PersonalLanWireTests/PersonalLanWireTests.swift").read_text(encoding="utf-8")
    for test in ("testRequestPlansExactPCContractAndScope","testResponseOriginPinRedirectStatusAndPairNotRetried","testStaleGenerationAndElapsedLease"):
        assert test in s


def test_no_http_failure_callback_is_terminal_scoped_and_explicit():
    flow=(BASE/"EphemeralLanRequestFlow.swift").read_text(encoding="utf-8")
    failure=flow.split("mutating func fail(requestID:",1)[1].split("mutating func accept(",1)[0]
    assert "failureGeneration==generation,requestID==active.plan.id" in failure
    assert "active.plan.generation==generation" in failure
    assert "guard observe(uptime),uptime>=active.started" in failure
    assert "reason == .peerAuthenticationFailed" in failure
    assert "disconnect()" in failure
    assert "reason == .deadline,uptime-active.started<Self.requestTimeout" in failure
    assert "throw EphemeralLanFlowError.deadlineNotReached" in failure
    assert "suspend()" in failure and "reason == .cancelled ? .cancelled : .unavailable" in failure
    for forbidden in ("beginPair(", "beginSnapshot(", "snapshotPlan(", "pairingPlan(", "headersForPinnedAdapter(", "URLSession", "URLRequest", "http://", "https://"):
        assert forbidden not in failure
    suspend=flow.split("mutating func suspend()",1)[1].split("mutating func disconnect()",1)[0]
    assert "generation=UUID()" in suspend and "pending=nil" in suspend and "session?.invalidatePresentation()" in suspend
    assert "usedInvites" not in suspend and "lastSnapshot" not in suspend
    suite=(DRAFT/"Tests/PersonalLanWireTests/PersonalLanWireTests.swift").read_text(encoding="utf-8")
    assert "testTransportDeadlineReleasesPendingButNotOlderPresentation" in suite
    assert "testTransportFailuresDoNotReuseQROrBypassRateOrTrust" in suite


def test_official_link_action_only_at_current_explicit_tap():
    flow=(BASE/"EphemeralLanRequestFlow.swift").read_text(encoding="utf-8")
    action=flow.split("mutating func officialCardAction(",1)[1]
    assert "explicitUserTap:Bool" in action
    assert "guard foreground else" in action and "suspend()" in action
    assert "guard explicitUserTap else" in action
    assert "guard pending==nil" in action
    assert "try presentation(at:index,in:snapshot,now:now,uptime:uptime,foreground:foreground)" in action
    assert "let destination=card.officialURL" in action
    assert "PublicCaseLink.canonical(destination.absoluteString)==destination.absoluteString" in action
    assert "EphemeralLanOfficialCardAction(destination:destination)" in action
    for forbidden in ("openURL", "UIApplication", "URLSession", "URLRequest", "Link(destination:", "snapshot.cases", "publicURL", "beginSnapshot(", "beginPair("):
        assert forbidden not in action
    assert "EphemeralLanOfficialCardAction(redacted)" in flow
    view=(ROOT/"ios/drafts/PersonalLanValidation/PublicCaseDetailView.swift").read_text(encoding="utf-8")
    assert "officialCardAction(" not in view and "Button(" not in view and "openURL(" not in view
    suite=(DRAFT/"Tests/PersonalLanWireTests/PersonalLanWireTests.swift").read_text(encoding="utf-8")
    assert "testOfficialCardActionRequiresExplicitTapAndCurrentLease" in suite
    assert "testOfficialCardActionFailsAfterExpiryFailureOrRevocation" in suite
