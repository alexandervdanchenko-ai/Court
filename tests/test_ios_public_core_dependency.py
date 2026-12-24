"""Portable dependency and extraction checks, not Swift compiler evidence."""
import hashlib
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT/"ios"
SHARED=IOS/"CourtPublicCore"
SOURCES=SHARED/"Sources/CourtPublicCore"
LEGACY=IOS/"CourtCore/Sources/CourtCore"
DRAFT=IOS/"drafts/PersonalLanWire"
DRAFT_SRC=DRAFT/"Sources/PersonalLanWireDraft"

def body(path):
    return path.read_text(encoding="utf-8")

def test_draft_only_depends_on_explicit_public_core_sources():
    shared=body(SHARED/"Package.swift")
    draft=body(DRAFT/"Package.swift")
    assert 'dependencies:' not in shared.split('targets: [',1)[0]
    assert 'sources: ["PublicCaseLink.swift", "CourtPublicHearingDate.swift"]' in shared
    assert {p.name for p in SOURCES.glob("*.swift")}=={"PublicCaseLink.swift","CourtPublicHearingDate.swift"}
    assert '.package(path: "../../CourtPublicCore")' in draft
    assert '.product(name: "CourtPublicCore", package: "CourtPublicCore")' in draft
    assert '.package(path: "../../CourtCore")' not in draft
    assert 'sources: ["EphemeralLanWire.swift", "EphemeralLanPublicCardPresentation.swift", "EphemeralLanRequestFlow.swift"]' in draft
    assert {p.name for p in DRAFT_SRC.glob("*.swift")}=={"EphemeralLanWire.swift","EphemeralLanPublicCardPresentation.swift","EphemeralLanRequestFlow.swift"}
    for p in list(SOURCES.glob("*.swift"))+list(DRAFT_SRC.glob("*.swift")):
        code=body(p)
        imports={line.strip() for line in code.splitlines() if line.startswith("import ")}
        assert imports <= {"import Foundation","import CoreFoundation","import CryptoKit","import CourtPublicCore"}
        for forbidden in ("import CourtCore","URLSession","URLRequest","SecTrust","NWConnection","UserDefaults","FileManager","StoreKit","UIApplication"):
            assert forbidden not in code

def test_public_link_validator_exact_move_and_old_module_source_api():
    # The URL validator/paste sanitization prefix remains byte-for-byte
    # identical to the exact reviewed parent9d8434e; only registry changed.
    raw=(SOURCES/"PublicCaseLink.swift").read_bytes()
    prefix=raw.split(b"/// In-memory manual registry primitive",1)[0]
    assert hashlib.sha256(prefix).hexdigest()=="da9939712232690fbd09652d265ffdf0f20c0658607c91cd4e03b74b75e6659a"
    compat=body(LEGACY/"PublicCaseLink.swift")
    assert "public typealias PublicCaseLink = CourtPublicCore.PublicCaseLink" in compat
    assert "public typealias PublicCaseLinkRegistry = CourtPublicCore.PublicCaseLinkRegistry" in compat
    manifest=body(IOS/"CourtCore/Package.swift")
    assert '.package(path: "../CourtPublicCore")' in manifest
    assert '.target(name: "CourtCore", dependencies: [.product(name: "CourtPublicCore", package: "CourtPublicCore")])' in manifest

def test_legacy_date_helper_forwards_to_single_wall_clock_implementation():
    reader=body(LEGACY/"PersonalReader.swift")
    helper=body(SOURCES/"CourtPublicHearingDate.swift")
    view=body(DRAFT_SRC/"EphemeralLanPublicCardPresentation.swift")
    assert "public struct PersonalHearingDate {" in reader
    assert "public static func parse(_ raw:String) -> PersonalHearingDate?" in reader
    assert "CourtPublicHearingDate.parse(raw)" in reader
    assert "CourtPublicHearingCalendar.calendar" in reader
    assert "CourtPublicHearingCalendar.dateText(date)" in reader
    assert "CourtPublicHearingCalendar.timeText(date)" in reader
    assert "NSRegularExpression" not in reader.split("public struct PersonalHearingDate",1)[1].split("public enum PersonalRegistryFilter",1)[0]
    for marker in ("roundtrip.year==year","roundtrip.hour==hour","hasKnownTime:number(4) != nil","TimeZone(secondsFromGMT:3*3600)!"):
        assert marker in helper
    assert "CourtPublicHearingDate.parse(record.nextHearing)" in view
    assert 'time != "00:00"' in view
    suite=body(SHARED/"Tests/CourtPublicCoreTests/PublicHelpersTests.swift")
    assert "testWallClockRemainsLocalAndDateOnly" in suite
    assert "testPublicIdentityAndRegistry" in suite
