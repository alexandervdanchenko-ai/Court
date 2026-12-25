import Foundation
import XCTest
@testable import CourtCore

/// Existing four-field snapshot, all synthetic civil-date anchors.
final class PersonalAnchoredAgendaTests: XCTestCase {
    private struct Fixture: Decodable {
        struct Range: Decodable {
            let period:String
            let anchor:String
            let start:String
            let end:String
            let previous:String
            let next:String
        }
        let windows:[Range]
        let now:String
        let selected_week:String
        let rows:[PersonalReaderCase]
        let selected_week_rows:[Int]
        let rolling_rows:[Int]
        let undated:Int
        let past:Int
    }
    private func fixture() throws -> Fixture {
        let url=try XCTUnwrap(Bundle.module.url(forResource:"personal_anchored_agenda",
            withExtension:"json",subdirectory:"Fixtures"))
        return try JSONDecoder().decode(Fixture.self,from:Data(contentsOf:url))
    }
    private func day(_ raw:String) throws -> Date {
        try XCTUnwrap(PersonalHearingDate.parse(raw)).date
    }
    func testExactSelectedRangesAndAdjacentNavigation() throws {
        for f in try fixture().windows {
            let period=try XCTUnwrap(PersonalAgendaPeriod(rawValue:f.period))
            let anchor=try day(f.anchor)
            let range=try XCTUnwrap(PersonalAgenda.window(period:period,anchor:anchor))
            XCTAssertEqual(range.start,try day(f.start))
            XCTAssertEqual(range.end,try day(f.end))
            XCTAssertEqual(PersonalAgenda.adjacentAnchor(period:period,anchor:anchor,direction:-1),try day(f.previous))
            XCTAssertEqual(PersonalAgenda.adjacentAnchor(period:period,anchor:anchor,direction:1),try day(f.next))
            XCTAssertTrue(range.title.hasPrefix(PersonalAgenda.dateText(range.start)))
        }
    }
    func testSelectedPastWeekAndRollingModesRemainIndependent() throws {
        let f=try fixture(),now=try day(f.now),anchor=try day(f.selected_week)
        let week=PersonalAgenda.build(cases:f.rows,period:.calendarWeek,now:now,anchor:anchor)
        XCTAssertEqual(week.days.flatMap { $0.cases },f.selected_week_rows.map { f.rows[$0] })
        XCTAssertEqual(week.withoutDate,f.undated)
        XCTAssertEqual(week.pastDate,f.past)
        for period in [PersonalAgendaPeriod.nextSevenDays,.upcoming] {
            XCTAssertNil(PersonalAgenda.window(period:period,anchor:anchor))
            XCTAssertNil(PersonalAgenda.adjacentAnchor(period:period,anchor:anchor,direction:1))
            let rolling=PersonalAgenda.build(cases:f.rows,period:period,now:now,anchor:anchor)
            XCTAssertEqual(rolling.days.flatMap { $0.cases },f.rolling_rows.map { f.rows[$0] })
        }
    }
    func testInvalidAnchorAndDirectionHaveNoFallbackRange() throws {
        let f=try fixture(),anchor=try day(f.selected_week),now=try day(f.now)
        let outside=Date(timeIntervalSinceReferenceDate:400_000_000_000)
        XCTAssertNil(PersonalAgenda.window(period:.today,anchor:outside))
        XCTAssertNil(PersonalAgenda.adjacentAnchor(period:.today,anchor:anchor,direction:0))
        XCTAssertNil(PersonalAgenda.adjacentAnchor(period:.calendarWeek,anchor:anchor,direction:7))
        let empty=PersonalAgenda.build(cases:f.rows,period:.thisMonth,now:now,anchor:outside)
        XCTAssertTrue(empty.days.isEmpty)
        XCTAssertEqual(empty.withoutDate,f.undated)
        let last=try day("9999-12-31")
        XCTAssertNil(PersonalAgenda.adjacentAnchor(period:.today,anchor:last,direction:1))
    }
}
