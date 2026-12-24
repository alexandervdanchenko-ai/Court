import XCTest
@testable import PersonalNoteCalendarDraft

final class PersonalNoteCalendarTests: XCTestCase {
    let id="00000000-0000-0000-0000-000000000001"
    func record(kind:String="note",status:String="open",title:String="Synthetic title",body:String="Synthetic private body",
                day:String?=nil,dayEnd:String?=nil,start:String?=nil,end:String?=nil,zone:String?=nil) -> SelectedPersonalNote {
        SelectedPersonalNote(id:id,version:1,kind:kind,status:status,title:title,body:body,
                             day:day,dayEnd:dayEnd,start:start,end:end,zoneID:zone)
    }
    func project(_ r:SelectedPersonalNote,includeBody:Bool=false,version:Int64=1) -> PersonalNoteCalendarIntent? {
        PersonalNoteCalendarIntent.project(r,selectedID:id,selectedVersion:version,includeBody:includeBody)
    }
    func testDatedBodyRequiresSeparateExplicitChoice() throws {
        let r=record(day:"2028-02-28",dayEnd:"2028-02-29")
        let minimal=try XCTUnwrap(project(r))
        XCTAssertEqual(minimal.title,"Synthetic title")
        XCTAssertNil(minimal.body)
        XCTAssertEqual(minimal.timing,.allDay(first:"2028-02-28",lastInclusive:"2028-02-29",endExclusive:"2028-03-01"))
        let detailed=try XCTUnwrap(project(r,includeBody:true))
        XCTAssertEqual(detailed.body,"Synthetic private body")
        XCTAssertFalse(String(reflecting:detailed).contains("Synthetic private body"))
        XCTAssertNil(project(r,version:2))
        XCTAssertNil(PersonalNoteCalendarIntent.project(r,selectedID:"other",selectedVersion:1))
    }
    func testNoInventedDateAndRejectsInvalidOrMixedTiming() {
        for r in [record(),record(kind:"task",day:"2027-01-21"),
                  record(status:"cancelled",day:"2027-01-21"),record(title:" ",day:"2027-01-21"),
                  record(day:"2027-02-29"),record(day:"9999-12-31"),
                  record(day:"2027-01-22",dayEnd:"2027-01-21"),
                  record(day:"2027-01-21",start:"2027-01-21T09:30+03:00"),
                  record(dayEnd:"2027-01-21")] {
            XCTAssertNil(project(r))
        }
    }
    func testTimedOffsetsPreserveExactInstantAndRejectMismatch() throws {
        let start="2027-01-21T09:30+03:00",end="2027-01-21T10:00+03:00"
        let value=try XCTUnwrap(project(record(start:start,end:end,zone:"Europe/Moscow")))
        XCTAssertEqual(value.timing,.timed(start:start,end:end,zoneID:"Europe/Moscow"))
        XCTAssertNil(project(record(start:"2027-01-21T09:30+02:00",end:end,zone:"Europe/Moscow")))
        XCTAssertNil(project(record(start:start,end:start,zone:"Europe/Moscow")))
        XCTAssertNil(project(record(start:start,end:end)))
        XCTAssertNil(project(record(start:"2027-03-28T02:30+01:00",end:"2027-03-28T04:30+02:00",zone:"Europe/Berlin")))
        // The autumn overlap is explicit with distinct stored offsets.
        let overlap=project(record(start:"2027-10-31T02:30+02:00",end:"2027-10-31T02:30+01:00",zone:"Europe/Berlin"))
        XCTAssertNotNil(overlap)
        XCTAssertNil(project(record(start:"2027-10-31T02:30+01:00",end:"2027-10-31T02:30+02:00",zone:"Europe/Berlin")))
    }

    func testNativeEditorValuesPreserveFloatingCivilRangeAndExactTime() throws {
        let berlin=try XCTUnwrap(TimeZone(identifier:"Europe/Berlin"))
        let note=try XCTUnwrap(project(record(day:"2027-03-28")))
        let values=try XCTUnwrap(note.editorValues(allDayZone:berlin))
        XCTAssertTrue(values.isAllDay)
        XCTAssertNil(values.timeZone)
        XCTAssertNil(values.body)
        XCTAssertEqual(values.end.timeIntervalSince(values.start),23*3600)
        var calendar=Calendar(identifier:.gregorian);calendar.timeZone=berlin
        XCTAssertEqual(calendar.component(.day,from:values.start),28)
        XCTAssertEqual(calendar.component(.day,from:values.end),29)
        let apia=try XCTUnwrap(TimeZone(identifier:"Pacific/Apia"))
        XCTAssertNil(project(record(day:"2011-12-30"))?.editorValues(allDayZone:apia))
        let timed=try XCTUnwrap(project(record(start:"2027-01-21T09:30+03:00",end:"2027-01-21T10:00+03:00",zone:"Europe/Moscow"),includeBody:true))
        let timedValues=try XCTUnwrap(timed.editorValues(allDayZone:berlin))
        XCTAssertFalse(timedValues.isAllDay)
        XCTAssertEqual(timedValues.timeZone?.identifier,"Europe/Moscow")
        XCTAssertEqual(timedValues.end.timeIntervalSince(timedValues.start),1800)
        XCTAssertEqual(timedValues.body,"Synthetic private body")
        let subminute=try XCTUnwrap(project(record(start:"2027-01-21T09:30:01+03:00",end:"2027-01-21T10:00+03:00",zone:"Europe/Moscow")))
        XCTAssertNil(subminute.editorValues(allDayZone:berlin))
    }
}
