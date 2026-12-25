import Foundation
import XCTest
@testable import CourtPublicMonitor

final class LocalRegistryStateTests:XCTestCase {
    private let url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/11111111-2222-3333-4444-555555555555"

    private func proposal()->PublicObservation {
        let identity=PublicCaseIdentity(url:url,number:"33-1/2026",court:"Синтетический суд",uid:nil)
        let event=PublicHearing(date:"2026-12-22",time:"13:15",eventType:"preliminary",
                                stage:"Предварительное заседание",room:"101",result:"")
        return PublicObservation(identity:identity,status:"В производстве",result:"",hearings:[event],checkedAt:1_798_000_000)
    }

    func testManualImportNoImplicitOptInAndAliasDedup() throws {
        var state=LocalRegistryState()
        XCTAssertFalse(state.manualEnabled)
        let input=url+"\n"+url.replacingOccurrences(of:"www.",with:"")+"?participant=synthetic&back=search"+"\nhttps://evil.example"
        let report=state.importManual(input)
        XCTAssertEqual(report.added,1)
        XCTAssertEqual(report.duplicates,1)
        XCTAssertEqual(report.rejected,1)
        XCTAssertNil(state.entries.first?.identity)
        XCTAssertNil(state.entries.first?.lastGood)
        XCTAssertThrowsError(try state.confirm(proposal(),for:url))
        state.setManualEnabled(true)
        try state.confirm(proposal(),for:url)
        XCTAssertEqual(state.entries.first?.lastGood,proposal())
        XCTAssertThrowsError(try state.confirm(proposal(),for:url))
        try state.validate()
    }

    func testSuccessfulOnlyAndFailedCheckPreservesState() throws {
        var state=LocalRegistryState()
        _=state.importManual(url)
        state.setManualEnabled(true)
        let old=proposal()
        try state.confirm(old,for:url)
        let before=state
        XCTAssertThrowsError(try state.apply(PublicCheckResult(status:.manualRequired,proposal:nil,lastGood:old),for:url))
        XCTAssertEqual(state,before)
        let fresh=PublicObservation(identity:old.identity,status:old.status,result:old.result,
                                    hearings:old.hearings,checkedAt:old.checkedAt+1)
        try state.apply(PublicCheckResult(status:.verified,proposal:nil,lastGood:fresh),for:url)
        XCTAssertEqual(state.entries.first?.lastGood,fresh)
        XCTAssertThrowsError(try state.apply(PublicCheckResult(status:.verified,proposal:nil,lastGood:old),for:url))
        state.removeManually(url)
        XCTAssertTrue(state.entries.isEmpty)
    }

    func testEqualTimeConflictMissingHearingsAndOptOutRefused() throws {
        var state=LocalRegistryState()
        _=state.importManual(url)
        state.setManualEnabled(true)
        let old=proposal();try state.confirm(old,for:url)
        let before=state
        let conflicting=PublicObservation(identity:old.identity,status:"Другой статус",result:old.result,
                                          hearings:old.hearings,checkedAt:old.checkedAt)
        let missing=PublicObservation(identity:old.identity,status:old.status,result:old.result,
                                      hearings:[],checkedAt:old.checkedAt+1)
        for observation in [conflicting,missing] {
            XCTAssertThrowsError(try state.apply(PublicCheckResult(status:.verified,proposal:nil,lastGood:observation),for:url))
            XCTAssertEqual(state,before)
        }
        state.setManualEnabled(false)
        let disabled=state
        XCTAssertThrowsError(try state.apply(PublicCheckResult(status:.unchanged,proposal:nil,lastGood:old),for:url))
        XCTAssertEqual(disabled,state)
        try state.validate()
    }

    func testLocalRemovalNeverMassDeletesOtherLinks() throws {
        let second="https://kad.arbitr.ru/Card/00000000-0000-4000-8000-000000000002"
        var state=LocalRegistryState();_ = state.importManual(url+"\n"+second)
        XCTAssertEqual(state.entries.count,2)
        XCTAssertTrue(state.entries.allSatisfy { $0.identity==nil && $0.lastGood==nil })
        state.removeManually(url)
        XCTAssertEqual(state.entries.map { $0.url },[second])
        try state.validate()
    }
}
