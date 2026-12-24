"""Portable source contract checks; native Swift and editor acceptance pending."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
DRAFT=ROOT/"ios/drafts/PersonalNoteCalendar"
SOURCE=DRAFT/"Sources/PersonalNoteCalendarDraft/PersonalNoteCalendarIntent.swift"

def test_note_export_is_local_only_and_defaults_to_no_body():
    text=SOURCE.read_text(encoding="utf-8")
    assert "record.id==selectedID,record.version==selectedVersion,record.version>=1" in text
    assert 'record.kind=="note",record.status=="open"' in text
    assert "includeBody:Bool=false" in text
    assert "body:includeBody && !record.body.isEmpty ? record.body:nil" in text
    intent=text.split("public struct PersonalNoteCalendarIntent:",1)[1].split("public static func project(",1)[0]
    assert set(line.strip() for line in intent.splitlines() if "public let " in line)=={
        "public let title:String","public let timing:PersonalNoteCalendarTiming","public let body:String?"
    }
    for forbidden in ("import EventKit","import SwiftUI","URLSession","URLRequest","UserDefaults","FileManager","caseRef","location","category","reminders","EKEventStore"):
        assert forbidden not in text
    assert "PersonalNoteCalendarIntent(redacted)" in text

def test_note_calendar_requires_explicit_civil_or_offset_range():
    text=SOURCE.read_text(encoding="utf-8")
    assert "record.start==nil,record.end==nil,record.zoneID==nil" in text
    assert "last>=day,let endExclusive=nextDay(last)" in text
    assert ".allDay(first:day,lastInclusive:last,endExclusive:endExclusive)" in text
    assert "record.dayEnd==nil,let start=record.start,let end=record.end" in text
    assert "TimeZone.knownTimeZoneIdentifiers.contains(zoneID)" in text
    assert "zone.secondsFromGMT(for:instant)==offset" in text
    assert "b.seconds>a.seconds || (b.seconds==a.seconds && b.fraction>a.fraction)" in text
    assert ".timed(start:start,end:end,zoneID:zoneID)" in text
    assert "Date()" not in text

def test_separate_draft_and_pending_native_contract():
    package=(DRAFT/"Package.swift").read_text()
    assert 'sources: ["PersonalNoteCalendarIntent.swift"]' in package
    assert "dependencies:" not in package.split("targets: [",1)[0]
    for path in ("ios/project.yml","ios/drafts/PersonalLanWire/Package.swift","ios/drafts/PersonalLanValidation/project.json"):
        assert "PersonalNoteCalendarDraft" not in (ROOT/path).read_text(encoding="utf-8")
    native=(DRAFT/"Tests/PersonalNoteCalendarTests/PersonalNoteCalendarTests.swift").read_text()
    for name in ("testDatedBodyRequiresSeparateExplicitChoice","testNoInventedDateAndRejectsInvalidOrMixedTiming","testTimedOffsetsPreserveExactInstantAndRejectMismatch"):
        assert name in native
