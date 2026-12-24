"""Static v3 iOS foreground retry wiring. Native Swift/Xcode execution is separate."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "ios/CourtMobile/Sources/PersonalMobileClient.swift"
CORE = ROOT / "ios/CourtCore/Sources/CourtCore/PersonalReader.swift"


def section(source, start, end):
    return source.split(start, 1)[1].split(end, 1)[0]


def test_transport_retries_only_typed_transient_v3_failures():
    source = CLIENT.read_text(encoding="utf-8")
    transport = section(source, "enum PersonalMobileTransport", "/// Single atomic keychain")
    assert "[401,403].contains(http.statusCode)" in transport
    assert "[408,500,502,503,504].contains(http.statusCode)" in transport
    assert 'http.value(forHTTPHeaderField:"Retry-After")==nil' in transport
    assert "guard http.statusCode==200 else { throw PersonalReadError.invalidResponse }" in transport
    assert "catch let failure as URLError" in transport
    assert ".timedOut,.networkConnectionLost,.notConnectedToInternet" in transport
    assert ".cannotFindHost,.cannotConnectToHost,.dnsLookupFailed" in transport
    assert "throw PersonalReadError.invalidResponse" in transport
    assert "completionHandler(nil)" in source
    # No local LAN discovery / QR negotiation or transport fallback.
    core = CORE.read_text(encoding="utf-8")
    assert 'values["v"]=="3"' in core and 'url.path="/api/sync/snapshot"' in core
    assert "r.httpMethod=\"GET\"" in core


def test_foreground_retry_cannot_repair_new_qr_or_revive_hidden_snapshot():
    source = CLIENT.read_text(encoding="utf-8")
    assert "start(candidate:PersonalSavedPair(code:text,cursor:cursor),allowRecovery:false)" in source
    assert "start(candidate:record,allowRecovery:true)" in source
    failure = section(source, "let failure=error as? PersonalReadError", "// Retry only")
    assert "if allowRecovery,let delay=self.recovery.nextDelay(after:failure" in failure
    assert "else { self.recovery.clear() }" in failure
    request = section(source, "private func start(candidate:", "// Retry only")
    assert "self.conceal()" in request
    assert "try PersonalMobileKeychain.save" in request
    assert request.index("try PersonalMobileKeychain.save") < request.index("self.recovery.authenticated")
    assert "snapshot=nil; access=nil; checked=false" in source
    retry = section(source, "private func scheduleRetry", "// Revocation")
    assert "self.foreground,self.generation==epoch,!Task.isCancelled" in retry
    assert "!self.disconnectPending,!self.loading" in retry
    assert "self.recovery.isCurrent(" in retry and "self.refresh()" in retry
    assert "PersonalMobileTransport.fetch" not in retry and "snapshot" not in retry
    for start, end in (("func deactivate()", "private func conceal"),
                       ("func disconnect()", "func pair("),
                       ("func pair(", "func refresh()")):
        body = section(source, start, end)
        assert "recovery.clear()" in body and "suspend()" in body
    suspend = section(source, "private func suspend()", "func disconnect()")
    assert "retryTask?.cancel(); retryTask=nil" in suspend


def test_core_recovery_has_separate_bounded_clocks_and_clears_on_nontransient():
    core = CORE.read_text(encoding="utf-8")
    policy = section(core, "public struct PersonalReaderForegroundRetry", "public struct PersonalReaderCase")
    assert "access.presentationSeconds(now:now,requestElapsed:requestElapsed)>0" in policy
    assert "min(300,min(Double(access.access_until)-wall" in policy
    assert "wallDeadline=wall+seconds; uptimeDeadline=uptime+seconds" in policy
    assert "failure == .unavailable,isCurrent(now:now,uptime:uptime)" in policy
    assert "let delay:[TimeInterval]=[5,10,20,45]" in policy
    assert "seconds<wallDeadline-now.timeIntervalSince1970,seconds<uptimeDeadline-uptime" in policy
    assert "clear(); return nil" in policy
    assert "snapshot" not in policy
