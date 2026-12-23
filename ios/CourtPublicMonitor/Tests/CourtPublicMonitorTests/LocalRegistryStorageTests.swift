import CryptoKit
import Foundation
import XCTest
@testable import CourtPublicMonitor

final class LocalRegistryStorageTests:XCTestCase {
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
        state.remove(url)
        XCTAssertTrue(state.entries.isEmpty)
    }

    func testAESGCMRoundTripWrongKeyAndTamper() throws {
        var state=LocalRegistryState()
        _=state.importManual(url)
        state.setManualEnabled(true)
        try state.confirm(proposal(),for:url)
        let key=SymmetricKey(size:.bits256)
        let sealed=try LocalRegistryCodec.seal(state,key:key)
        XCTAssertNil(sealed.range(of:Data(url.utf8)))
        XCTAssertEqual(try LocalRegistryCodec.open(sealed,key:key),state)
        XCTAssertThrowsError(try LocalRegistryCodec.open(sealed,key:SymmetricKey(size:.bits256)))
        var tampered=sealed
        tampered[tampered.count-1] ^= 1
        XCTAssertThrowsError(try LocalRegistryCodec.open(tampered,key:key))
    }

    func testUnknownVersionAndDuplicateEntriesFailValidation() throws {
        let future=Data("{\"version\":2,\"manualEnabled\":false,\"entries\":[]}".utf8)
        let value=try JSONDecoder().decode(LocalRegistryState.self,from:future)
        XCTAssertThrowsError(try value.validate())
        let entry=["url":url]
        let duplicated=try JSONSerialization.data(withJSONObject:["version":1,"manualEnabled":false,"entries":[entry,entry]])
        let other=try JSONDecoder().decode(LocalRegistryState.self,from:duplicated)
        XCTAssertThrowsError(try other.validate())
    }
}
