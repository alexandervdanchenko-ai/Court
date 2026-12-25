"""Offline source contract and synthetic fixture only; no Swift/UI runtime."""
import json
from pathlib import Path

DRAFT=Path(__file__).parents[1]/"ios/drafts/PersonalLanWire"
BASE=DRAFT/"Sources/PersonalLanWireDraft"

def method(source,start,end):
    return source[source.index(start):source.index(end,source.index(start))]

def test_calendar_reuses_scope_and_lease_and_no_new_transport_or_action():
    wire=(BASE/"EphemeralLanWire.swift").read_text(encoding="utf-8")
    flow=(BASE/"EphemeralLanRequestFlow.swift").read_text(encoding="utf-8")
    guard=method(wire,"private mutating func requirePresentationLease","public mutating func presentation")
    assert "foreground,!revoked" in guard and "lease==snapshot.presentationLease" in guard
    assert "now<snapshot.accessUntil,now<snapshot.ownerUntil" in guard
    assert "uptime>=presentationUptime,uptime<presentationDeadline" in guard
    calendar=method(wire,"mutating func calendar(in snapshot","private func integer")
    assert "try requirePresentationLease(snapshot" in calendar
    assert "validDate(fromDay),validDate(throughDay),fromDay<=throughDay" in calendar
    assert "detailsAllowed:snapshot.version==5 && publicDetails" in calendar
    entry=method(flow,"mutating func calendar(in snapshot","/// Resolve again at the actual explicit tap")
    assert "guard foreground,var current=session" in entry and "suspend()" in entry
    assert "guard pending==nil" in entry and "guard observe(uptime)" in entry
    assert "defer { session=current }" in entry and "return try current.calendar" in entry
    for forbidden in ("URLSession", "Keychain", "UserDefaults", "EventKit", "openURL", "/api/", "Task {", "print("):
        assert forbidden not in entry and forbidden not in calendar

def test_calendar_civil_explicit_missing_and_distinct_rows_minimization():
    view=(BASE/"EphemeralLanPublicCardPresentation.swift").read_text(encoding="utf-8")
    assert "knownClock=detail.hearingTime" in view
    assert 'summary.hasKnownTime && time != "00:00" ? time : nil' in view
    assert "civilDay=nil" in view and "knownClock=nil" in view
    row=method(view,"struct EphemeralLanCalendarEntry","struct EphemeralLanCalendarDay")
    for field in ("snapshotIndex","day","clock","number","court","instance","eventType","room"):
        assert f"let {field}:" in row
    for forbidden in ("plaintiffs","defendants","caseRef","publicURL","officialURL","uid:", "Codable", "Date:", "URL:"):
        assert forbidden not in row
    calendar=method(view,"struct EphemeralLanCalendarPresentation","enum EphemeralLanCalendarError")
    assert "EphemeralLanPublicCardPresentation(record:record,detailsAllowed:detailsAllowed)" in calendar
    assert "records.enumerated()" in calendar and "undated+=1" in calendar
    assert "day >= fromDay,day <= throughDay" in calendar
    assert "return a.snapshotIndex < b.snapshotIndex" in calendar
    assert "case (_?,nil): return true" in calendar and "case (nil,_?): return false" in calendar
    assert "не полный список мероприятий" in calendar
    assert "(redacted)" in row and "(redacted)" in calendar

def test_actual_draft_entry_native_tests_and_fixture_scope_are_present():
    case=json.loads((DRAFT/"Tests/PersonalLanWireTests/Fixtures/personal_lan_v5_synthetic.json").read_text(encoding="utf-8"))
    rows=case["plaintext5"]["cases"]
    assert rows[0]["details"]["hearing_date"]=="2027-01-15"
    assert rows[0]["details"]["hearing_time"]=="10:30"
    assert rows[0]["details"]["hearing_type"]=="preliminary"
    assert rows[1]["next_hearing"]=="" and "details" not in rows[1]
    suite=(DRAFT/"Tests/PersonalLanWireTests/PersonalLanWireTests.swift").read_text(encoding="utf-8")
    for name in ("testCalendarUsesVerifiedFixtureAndCurrentFlowLease",
                 "testCalendarDateOnlyMidnightAndSameDayDistinctRowsWithoutFabrication",
                 "testCalendarExpiryFailureRevocationAndRollbackCannotReturnRows"):
        assert name in suite
    assert "flow.calendar(in:current" in suite and "body(f,\"envelope5\")" in suite
    assert '["00:00","10:30","10:30",nil]' in suite
