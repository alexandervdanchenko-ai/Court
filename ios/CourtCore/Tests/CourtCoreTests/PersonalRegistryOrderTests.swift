import Foundation
import XCTest
@testable import CourtCore

/// Synthetic four-field snapshot only, no authority or transport.
final class PersonalRegistryOrderTests: XCTestCase {
    private struct Fixture: Decodable {
        let now: String
        let rows: [PersonalReaderCase]
        let registry_order: [Int]
        let today_order: [Int]
    }
    private func fixture() throws -> Fixture {
        let url = try XCTUnwrap(Bundle.module.url(forResource: "personal_registry_order",
            withExtension: "json", subdirectory: "Fixtures"))
        return try JSONDecoder().decode(Fixture.self, from: Data(contentsOf: url))
    }
    func testKnownTimesFirstStableTiesAndInvalidDatesLast() throws {
        let f = try fixture()
        let result=PersonalAgenda.registryOrder(cases:f.rows)
        XCTAssertEqual(result, f.registry_order.map { f.rows[$0] })
        XCTAssertEqual(result.count,f.rows.count)
        // Explicit midnight is a real time; date-only is not.
        XCTAssertTrue(try XCTUnwrap(PersonalHearingDate.parse(f.rows[2].next_hearing)).hasKnownTime)
        XCTAssertFalse(try XCTUnwrap(PersonalHearingDate.parse(f.rows[0].next_hearing)).hasKnownTime)
        XCTAssertNil(PersonalHearingDate.parse(f.rows[3].next_hearing))
        XCTAssertNil(PersonalHearingDate.parse(f.rows[9].next_hearing))
        XCTAssertTrue(PersonalAgenda.registryOrder(cases:[]).isEmpty)
    }
    func testRegistryAndExistingAgendaAgreeWithinDay() throws {
        let f = try fixture()
        let now=try XCTUnwrap(PersonalHearingDate.parse(f.now)).date
        let today=PersonalAgenda.build(cases:f.rows,period:.today,now:now)
        let expected=f.today_order.map { f.rows[$0] }
        XCTAssertEqual(today.days.flatMap { $0.cases },expected)
        XCTAssertEqual(today.withoutDate,3)
        XCTAssertEqual(today.pastDate,1)
        let day=PersonalAgenda.calendar.startOfDay(for:now)
        let registryToday=PersonalAgenda.registryOrder(cases:f.rows).filter {
            guard let d=PersonalHearingDate.parse($0.next_hearing) else { return false }
            return PersonalAgenda.calendar.startOfDay(for:d.date)==day
        }
        XCTAssertEqual(registryToday,expected)
    }
}
