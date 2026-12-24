import XCTest
@testable import CourtPublicCore

final class PublicHelpersTests:XCTestCase {
    func testWallClockRemainsLocalAndDateOnly() throws {
        let day=try XCTUnwrap(CourtPublicHearingDate.parse("2026-12-24"))
        XCTAssertFalse(day.hasKnownTime)
        XCTAssertEqual(CourtPublicHearingCalendar.dateText(day.date),"24.12.2026")
        let midnight=try XCTUnwrap(CourtPublicHearingDate.parse("24.12.2026 00:00"))
        XCTAssertTrue(midnight.hasKnownTime)
        XCTAssertEqual(CourtPublicHearingCalendar.timeText(midnight.date),"00:00")
        XCTAssertNil(CourtPublicHearingDate.parse("2026-02-31"))
        XCTAssertNil(CourtPublicHearingDate.parse("2026-12-24T11:00:00Z"))
    }
    func testPublicIdentityAndRegistry() {
        let safe="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"
        XCTAssertEqual(PublicCaseLink.canonical(safe),safe)
        XCTAssertNil(PublicCaseLink.canonical(safe+"?token=secret"))
        XCTAssertNil(PublicCaseLink.canonical("https://ej.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1"))
        var registry=PublicCaseLinkRegistry()
        let report=registry.importManual(safe+"\n"+safe)
        XCTAssertEqual(report.added,1)
        XCTAssertEqual(report.duplicates,1)
    }
}
