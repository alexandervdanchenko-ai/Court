"""Source contract only: no Swift runtime or active iOS UI claim."""
from pathlib import Path
import json

DRAFT=Path(__file__).parents[1]/"ios/drafts/PersonalLanWire"
BASE=DRAFT/"Sources/PersonalLanWireDraft"

def test_public_card_source_guard_and_allowlisted_only():
    wire=(BASE/"EphemeralLanWire.swift").read_text(encoding="utf-8")
    view=(BASE/"EphemeralLanPublicCardPresentation.swift").read_text(encoding="utf-8")
    assert "presentationLease=nil" in wire and "lease==snapshot.presentationLease" in wire
    assert "foreground,!revoked" in wire and "now<snapshot.accessUntil" in wire
    assert "uptime>=presentationUptime,uptime<presentationDeadline" in wire
    assert "detailsAllowed:snapshot.version==5 && publicDetails" in wire
    for name in ("number","court","instance","eventType","hearingDate","hearingTime","room","plaintiffs","defendants","participantsNote","officialURL"):
        assert f"public let {name}:" in view
    assert "PublicCaseLink.canonical(url)==url" in view
    assert 'time != "00:00"' in view and "detail.hearingTime ?? missingTime" in view
    assert "detail.participantsComplete" in view and "detail.plaintiffTotal" in view
    for forbidden in ("URLSession(", "Keychain", "UserDefaults", "import SwiftUI", "openURL(", "Task {", "print("):
        assert forbidden not in view

def test_synthetic_fixture_contains_expected_scope_and_xctest_has_pending_native_gates():
    fixture=json.loads((DRAFT/"Tests/PersonalLanWireTests/Fixtures/personal_lan_v5_synthetic.json").read_text(encoding="utf-8"))
    case=fixture["plaintext5"]["cases"][0]
    assert case["details"]["plaintiffs"]==["Synthetic Plaintiff"]
    assert case["details"]["defendants"]==["Synthetic Defendant"]
    assert case["details"]["hearing_time"]=="10:30"
    assert case["details"]["room"]=="SYN_ROOM"
    assert "details" not in fixture["plaintext4"]["cases"][0]
    assert "details" not in fixture["plaintext5"]["cases"][1]
    suite=(DRAFT/"Tests/PersonalLanWireTests/PersonalLanWireTests.swift").read_text(encoding="utf-8")
    assert "testPresentationUsesOnlyScopedLatestForegroundSnapshot" in suite
    assert "testPurePresentationPartialNamesAndNoInventedMidnight" in suite
    assert "foreground:false" in suite and "s.revoke()" in suite
