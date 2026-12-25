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

    func testLocalSnapshotExactRoundTripAndRestorationInvalidatesPreview() throws {
        let first="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"
        let second="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000002"
        let third="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000003"
        var registry=PublicCaseLinkRegistry()
        XCTAssertEqual(registry.importManual(second+"\n"+first).added,2)
        let before=try registry.exportSnapshot()
        let object=try XCTUnwrap(try JSONSerialization.jsonObject(with:before) as? [String:Any])
        XCTAssertEqual(Set(object.keys),Set(["version","links"]))
        XCTAssertEqual(object["version"] as? Int,1)
        XCTAssertEqual(object["links"] as? [String],[second,first])
        XCTAssertEqual(try registry.exportSnapshot(),before)
        var restored=PublicCaseLinkRegistry()
        try restored.restoreSnapshot(before,confirmed:true)
        XCTAssertEqual(restored.links,[second,first])
        XCTAssertEqual(try restored.exportSnapshot(),before)

        let stale=registry.previewManualImport(third)
        try registry.restoreSnapshot(before,confirmed:true)
        XCTAssertNil(registry.commitManualImport(stale,confirmed:true))
        XCTAssertEqual(registry.links,[second,first])
        let empty=try PublicCaseLinkRegistry().exportSnapshot()
        try restored.restoreSnapshot(empty,confirmed:true)
        XCTAssertTrue(restored.links.isEmpty)
    }

    func testLocalSnapshotMalformedUnknownDuplicateAndDeclinedRestoreAreAtomic() throws {
        let first="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"
        let second="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000002"
        var registry=PublicCaseLinkRegistry()
        _=registry.importManual(first)
        let original=try registry.exportSnapshot()
        let preview=registry.previewManualImport(second)
        let json=try XCTUnwrap(String(data:original,encoding:.utf8))
        let duplicateKey=json.replacingOccurrences(of:"\"version\":1",with:"\"version\":1,\"version\":1")
        let unknownKey=json.replacingOccurrences(of:"\"version\":1",with:"\"version\":1,\"participant\":\"SYNTHETIC\"")
        let unknownVersion=json.replacingOccurrences(of:"\"version\":1",with:"\"version\":2")
        let nonCanonical=json.replacingOccurrences(of:"https://",with:"http://")
        let duplicateLink=json.replacingOccurrences(of:"\""+first+"\"",with:"\""+first+"\",\""+first+"\"")
        for raw in [duplicateKey,unknownKey,unknownVersion,nonCanonical,duplicateLink,json+"\n","{","{\"links\":[],\"version\":\"1\"}"] {
            XCTAssertThrowsError(try registry.restoreSnapshot(Data(raw.utf8),confirmed:true),raw) {
                XCTAssertEqual($0 as? PublicCaseLinkRegistry.SnapshotError,.invalid)
            }
            XCTAssertEqual(registry.links,[first])
            XCTAssertEqual(try registry.exportSnapshot(),original)
        }
        XCTAssertThrowsError(try registry.restoreSnapshot(original,confirmed:false)) {
            XCTAssertEqual($0 as? PublicCaseLinkRegistry.SnapshotError,.confirmationRequired)
        }
        XCTAssertThrowsError(try registry.restoreSnapshot(Data(repeating:0,count:PublicCaseLinkRegistry.maxSnapshotBytes+1),confirmed:true)) {
            XCTAssertEqual($0 as? PublicCaseLinkRegistry.SnapshotError,.tooLarge)
        }
        // Failed/declined restore must not rotate the local revision.
        XCTAssertEqual(registry.commitManualImport(preview,confirmed:true)?.added,1)
        XCTAssertEqual(registry.links,[first,second])
    }

    func testLocalManualLinkListFlowPreviewCancelAndExplicitConfirm() throws {
        let first="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-0000-0000-000000000001"
        let second="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000002"
        var flow=LocalManualLinkListFlow()
        flow.prepare(first+"?participant=SYNTHETIC_PRIVATE\n"+first+"\nhttps://evil.invalid/")
        let preview=try XCTUnwrap(flow.pending)
        XCTAssertEqual(preview.additions,[first])
        XCTAssertEqual(preview.report.added,1)
        XCTAssertEqual(preview.report.duplicates,1)
        XCTAssertEqual(preview.report.rejected,1)
        XCTAssertTrue(flow.links.isEmpty)
        XCTAssertFalse(String(reflecting:flow).contains("SYNTHETIC_PRIVATE"))
        flow.cancel()
        XCTAssertNil(flow.pending)
        XCTAssertNil(flow.confirm())
        XCTAssertTrue(flow.links.isEmpty)
        flow.prepare(first)
        flow.prepare(second) // replacement cannot confirm a superseded preview
        XCTAssertEqual(flow.pending?.additions,[second])
        XCTAssertEqual(flow.confirm()?.added,1)
        XCTAssertNil(flow.pending)
        XCTAssertEqual(flow.links,[second])
        XCTAssertNil(flow.confirm())
        flow.prepare(second+"\n"+first)
        XCTAssertEqual(flow.pending?.report.duplicates,1)
        XCTAssertEqual(flow.confirm()?.added,1)
        XCTAssertEqual(flow.links,[second,first])
        flow.prepare(String(repeating:"x",count:4*1024*1024+1))
        XCTAssertEqual(flow.pending?.report.tooLarge,true)
        XCTAssertNil(flow.confirm())
        XCTAssertEqual(flow.links,[second,first])
    }
}
