import Foundation
import XCTest
@testable import CourtCore

final class PersonalReaderTests: XCTestCase {
    private func fixture() throws -> [String:Any] {
        let path=try XCTUnwrap(Bundle.module.url(forResource:"personal_v3",withExtension:"json",subdirectory:"Fixtures"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with:Data(contentsOf:path)) as? [String:Any])
    }
    private func values() throws -> (PersonalReaderPair,[String:Any],Date,String,String) {
        let f=try fixture()
        let code=try XCTUnwrap(f["code"] as? String), origin=try XCTUnwrap(f["origin"] as? String)
        let pair=try PersonalReaderPair(code:code,trustedOrigin:origin)
        let envelope=try XCTUnwrap(f["envelope"] as? [String:Any])
        let now=Date(timeIntervalSince1970:TimeInterval(try XCTUnwrap(f["now"] as? Int)))
        return (pair,envelope,now,code,origin)
    }
    private func data(_ envelope:[String:Any]) throws -> Data {
        try JSONSerialization.data(withJSONObject:envelope)
    }

    func testPythonFixtureAndReadOnlyRequest() throws {
        let (pair,env,now,code,_)=try values()
        let request=try PersonalReaderProtocol.request(for:pair)
        XCTAssertEqual(request.httpMethod,"GET")
        XCTAssertEqual(request.url?.host,"license.example.invalid")
        XCTAssertEqual(request.url?.path,"/api/sync/snapshot")
        XCTAssertEqual(request.url?.query,"node_id=p-synthetic-node&after=0")
        XCTAssertNil(request.httpBody)
        XCTAssertFalse(request.url!.absoluteString.contains("ps1_"))
        XCTAssertFalse(String(describing:pair).contains(code))
        let verified=try PersonalReaderProtocol.decode(data(env),pair:pair,previous:nil,now:now)
        XCTAssertEqual(verified.snapshot?.cases.first?.number,"SYN_CASE")
        XCTAssertEqual(verified.cursor?.sequence,9)
        XCTAssertEqual(verified.access.access_until,Int64(now.timeIntervalSince1970)+5*86400)
        let same=try PersonalReaderProtocol.decode(data(env),pair:pair,previous:verified.cursor,now:now)
        XCTAssertEqual(same.cursor,verified.cursor)
    }
    func testPairRejectsOriginDuplicateLegacyAndExtraField() throws {
        let (_,_,_,code,origin)=try values()
        XCTAssertThrowsError(try PersonalReaderPair(code:code,trustedOrigin:"https://other.example.invalid"))
        XCTAssertThrowsError(try PersonalReaderPair(code:code+"&t=foo",trustedOrigin:origin))
        XCTAssertThrowsError(try PersonalReaderPair(code:code+"&a=legacy",trustedOrigin:origin))
        XCTAssertThrowsError(try PersonalReaderPair(code:code.replacingOccurrences(of:"pair-personal",with:"pair"),trustedOrigin:origin))
        XCTAssertThrowsError(try PersonalReaderPair(code:code+"#fragment",trustedOrigin:origin))
    }
    func testWrongNodeTamperAndRollbackDoNotAdvanceCursor() throws {
        let (pair,original,now,_,_)=try values()
        let ok=try PersonalReaderProtocol.decode(data(original),pair:pair,previous:nil,now:now)
        var env=original
        var rows=try XCTUnwrap(env["items"] as? [[String:Any]])
        rows[0]["server_seq"]=8; env["items"]=rows
        XCTAssertThrowsError(try PersonalReaderProtocol.decode(data(env),pair:pair,previous:ok.cursor,now:now)) {
            XCTAssertEqual($0 as? PersonalReadError,.rollback)
        }
        rows[0]["server_seq"]=10
        env["items"]=rows // same authenticated upload must not acquire a new seq
        XCTAssertThrowsError(try PersonalReaderProtocol.decode(data(env),pair:pair,previous:ok.cursor,now:now))
        rows[0]["node_id"]="foreign-node"; env["items"]=rows
        XCTAssertThrowsError(try PersonalReaderProtocol.decode(data(env),pair:pair,previous:nil,now:now))
        rows[0]["node_id"]="p-synthetic-node";rows[0]["sha256"]=String(repeating:"0",count:64);env["items"]=rows
        XCTAssertThrowsError(try PersonalReaderProtocol.decode(data(env),pair:pair,previous:nil,now:now))
    }
    func testAccessExpiryAndEmptySnapshot() throws {
        let (pair,original,now,_,_)=try values()
        let ok=try PersonalReaderProtocol.decode(data(original),pair:pair,previous:nil,now:now)
        var env=original;env["items"]=[[String:Any]]()
        XCTAssertNil(try PersonalReaderProtocol.decode(data(env),pair:pair,previous:nil,now:now).snapshot)
        XCTAssertThrowsError(try PersonalReaderProtocol.decode(data(env),pair:pair,previous:ok.cursor,now:now))
        var access=try XCTUnwrap(env["access"] as? [String:Any])
        access["access_until"]=Int64(now.timeIntervalSince1970)
        env["access"]=access
        XCTAssertThrowsError(try PersonalReaderProtocol.decode(data(env),pair:pair,previous:nil,now:now))
        XCTAssertThrowsError(try PersonalReaderProtocol.decode(data(original),pair:pair,previous:nil,now:now.addingTimeInterval(1000)))
    }
    func testPresentationLeaseAndStaleSnapshot() throws {
        let (pair,original,now,_,_)=try values()
        let valid=try PersonalReaderProtocol.decode(data(original),pair:pair,previous:nil,now:now)
        XCTAssertEqual(valid.access.presentationSeconds(now:now,requestElapsed:5),60)
        let at=Int64(now.timeIntervalSince1970)
        let short=PersonalReaderAccess(checked_at:at,subscription_until:at+86400,access_until:at+10)
        XCTAssertEqual(short.presentationSeconds(now:now.addingTimeInterval(-120),requestElapsed:6),4)
        XCTAssertEqual(short.presentationSeconds(now:now.addingTimeInterval(9),requestElapsed:1),1)
        XCTAssertEqual(short.presentationSeconds(now:now,requestElapsed:11),0)
        XCTAssertEqual(short.presentationSeconds(now:now,requestElapsed:.infinity),0)
        let snapshot=try XCTUnwrap(valid.snapshot)
        XCTAssertFalse(snapshot.isStale(checkedAt:snapshot.generated+45*60))
        XCTAssertTrue(snapshot.isStale(checkedAt:snapshot.generated+45*60+1))
    }
}
