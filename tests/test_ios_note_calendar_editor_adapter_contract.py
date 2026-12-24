"""Portable editor adapter source checks; native Swift/EventKitUI pending."""
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
IOS=ROOT/"ios"
EDITOR=IOS/"drafts/PersonalNoteCalendarEditor"
NOTE=IOS/"drafts/PersonalNoteCalendar"

def test_editor_is_ios17_only_unactivated_package():
    package=(EDITOR/"Package.swift").read_text()
    assert ".iOS(.v17)" in package
    assert '.package(path: "../PersonalNoteCalendar")' in package
    assert 'sources: ["PersonalNoteCalendarEditor.swift"]' in package
    source=(EDITOR/"Sources/PersonalNoteCalendarEditorDraft/PersonalNoteCalendarEditor.swift").read_text()
    assert source.startswith("#if os(iOS) && canImport(EventKitUI)")
    assert "@available(iOS 17.0, *)" in source and "@MainActor" in source
    for p in (IOS/"project.yml",IOS/"drafts/PersonalLanWire/Package.swift",IOS/"drafts/PersonalLanValidation/project.json",NOTE/"Package.swift"):
        assert "PersonalNoteCalendarEditorDraft" not in p.read_text(encoding="utf-8")

def test_editor_only_after_explicit_revalidated_approved_preview():
    s=(EDITOR/"Sources/PersonalNoteCalendarEditorDraft/PersonalNoteCalendarEditor.swift").read_text()
    assert "guard explicitUserTap,!preparing,!finishing,active==nil,canPresent(host)" in s
    assert "resolveCurrent(selectedID)" in s
    assert "selectedVersion:selectedVersion,includeBody:includeBody" in s
    assert "intent==approvedPreview" in s and "includeBody:Bool=false" in s
    assert "previewedAllDayZoneID==systemZone.identifier" in s
    assert "windowScene?.activationState == .foregroundActive" in s
    assert s.index("intent==approvedPreview")<s.index("let store=EKEventStore()")
    assert s.index("!preparationCancelled,let values=intent.editorValues")<s.index("let store=EKEventStore()")
    assert "editor.eventStore=store" in s and "editor.event=event" in s
    props={line.strip() for line in s.splitlines() if line.strip().startswith("event.")}
    assert props=={"event.title=values.title","event.startDate=values.start","event.endDate=values.end",
                   "event.isAllDay=values.isAllDay","event.timeZone=values.timeZone","event.notes=values.body"}
    assert "host.present(editor,animated:true)" in s
    for forbidden in ("requestAccess(","requestFullAccess","requestWriteOnlyAccess","authorizationStatus(",".calendars(",".calendar(","defaultCalendarForNewEvents","events(matching:",".save(",".remove(","eventIdentifier","controller.event","URLSession","UserDefaults","FileManager","print("):
        assert forbidden not in s

def test_native_cancellation_and_exact_date_preparation():
    s=(EDITOR/"Sources/PersonalNoteCalendarEditorDraft/PersonalNoteCalendarEditor.swift").read_text()
    assert "if preparing { preparationCancelled=true }" in s
    assert "cancelEditing:true" in s and "if cancelEditing { controller.cancelEditing() }" in s
    assert "case .saved: finish(controller,result:.userSelectedSave)" in s
    assert "case .canceled: finish(controller,result:.userCancelled)" in s
    assert "case .deleted: finish(controller,result:.unconfirmed)" in s
    assert "current.editor===controller" in s and "controller.editViewDelegate=nil" in s
    assert "controller.dismiss(animated:true,completion:done)" in s
    core=(NOTE/"Sources/PersonalNoteCalendarDraft/PersonalNoteCalendarIntent.swift").read_text()
    assert "localMidnight(first,zone:allDayZone)" in core
    assert "localMidnight(endExclusive,zone:allDayZone)" in core
    assert "isAllDay:true,timeZone:nil" in core
    assert "r.hour==0,r.minute==0,r.second==0" in core
    assert "a.fraction==0,b.fraction==0,a.seconds%60==0,b.seconds%60==0" in core
    assert "isAllDay:false,timeZone:zone" in core
    native=(NOTE/"Tests/PersonalNoteCalendarTests/PersonalNoteCalendarTests.swift").read_text()
    assert "testNativeEditorValuesPreserveFloatingCivilRangeAndExactTime" in native
