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

    func testManualImportPreviewCommitsOnlyOnExplicitConfirmation() throws {
        var registry=PublicCaseLinkRegistry()
        let safe="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-0000-0000-000000000001"
        let preview=registry.previewManualImport(safe+"?participant=SYNTHETIC_PRIVATE\n"+safe+"\nhttps://evil.invalid/")
        XCTAssertTrue(registry.links.isEmpty)
        XCTAssertEqual(preview.additions,[safe])
        XCTAssertEqual(preview.report.added,1)
        XCTAssertEqual(preview.report.duplicates,1)
        XCTAssertEqual(preview.report.rejected,1)
        XCTAssertFalse(String(reflecting:preview).contains("SYNTHETIC_PRIVATE"))
        XCTAssertFalse(String(reflecting:preview).contains("mos-gorsud"))
        XCTAssertNil(registry.commitManualImport(preview,confirmed:false))
        XCTAssertTrue(registry.links.isEmpty)
        XCTAssertEqual(registry.commitManualImport(preview,confirmed:true),preview.report)
        XCTAssertEqual(registry.links,[safe])
        XCTAssertNil(registry.commitManualImport(preview,confirmed:true))
        XCTAssertEqual(registry.links,[safe])
    }

    func testManualImportPreviewInvalidatedByInterveningChangeEvenABA() throws {
        var registry=PublicCaseLinkRegistry()
        let first="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"
        let second="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000002"
        XCTAssertEqual(registry.importManual(first).added,1)
        let stale=registry.previewManualImport(second)
        registry.remove(first)
        XCTAssertEqual(registry.importManual(first).added,1)
        XCTAssertEqual(registry.links,[first]) // same content, different revision
        XCTAssertNil(registry.commitManualImport(stale,confirmed:true))
        XCTAssertEqual(registry.links,[first])
        let fresh=registry.previewManualImport(second)
        // No-op removal is not a change.
        registry.remove("not-a-current-link")
        XCTAssertEqual(registry.commitManualImport(fresh,confirmed:true)?.added,1)
        XCTAssertEqual(registry.links,[first,second])
        let duplicate=registry.previewManualImport(first)
        XCTAssertEqual(registry.commitManualImport(duplicate,confirmed:true)?.duplicates,1)
        XCTAssertEqual(registry.links,[first,second])
        let oversized=registry.previewManualImport(String(repeating:"x",count:4*1024*1024+1))
        XCTAssertTrue(oversized.report.tooLarge)
        XCTAssertNil(registry.commitManualImport(oversized,confirmed:true))
        XCTAssertEqual(registry.links,[first,second])
    }
}
