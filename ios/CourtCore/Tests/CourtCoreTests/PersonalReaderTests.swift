import CryptoKit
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
    func testPersonalAgendaMoscowDayAndUnknownTimes() throws {
        // 22 Dec 22:30 UTC is already 23 Dec in Moscow.
        let now=try XCTUnwrap(ISO8601DateFormatter().date(from:"2026-12-22T22:30:00Z"))
        func row(_ number:String,_ hearing:String) -> PersonalReaderCase {
            PersonalReaderCase(number:number,court_name:"Synthetic court",instance:"test",next_hearing:hearing)
        }
        let cases=[row("date-only","2026-12-23"),row("morning","23.12.2026 09:00"),
                   row("midnight","2026-12-23 00:00"),row("past","2026-12-22 23:59"),
                   row("tomorrow","24.12.2026"),row("day-seven","2026-12-29 10:00"),
                   row("day-eight","2026-12-30 10:00"),row("unknown",""),
                   row("malformed","неизвестно")]
        let today=PersonalAgenda.build(cases:cases,period:.today,now:now)
        XCTAssertEqual(today.count,3)
        XCTAssertEqual(today.withoutDate,2)
        XCTAssertEqual(today.pastDate,1)
        XCTAssertEqual(today.days.first?.cases.map { $0.number },["midnight","morning","date-only"])
        XCTAssertEqual(today.days.first.map { PersonalAgenda.dateText($0.day) },"23.12.2026")
        let week=PersonalAgenda.build(cases:cases,period:.nextSevenDays,now:now)
        XCTAssertEqual(week.days.map { PersonalAgenda.dateText($0.day) },["23.12.2026","24.12.2026","29.12.2026"])
        XCTAssertEqual(week.count,5)
        let upcoming=PersonalAgenda.build(cases:cases,period:.upcoming,now:now)
        XCTAssertEqual(upcoming.count,6)
        XCTAssertEqual(upcoming.days.last?.cases.first?.number,"day-eight")
        XCTAssertTrue(PersonalAgenda.build(cases:[],period:.today,now:now).days.isEmpty)
    }
    func testPersonalAgendaCurrentMonthMoscowYearBoundary() throws {
        // UTC still December, Moscow is already January. Month includes
        // earlier snapshot dates in the selected month, never next month.
        let now=try XCTUnwrap(ISO8601DateFormatter().date(from:"2026-12-31T22:30:00Z"))
        func row(_ number:String,_ hearing:String) -> PersonalReaderCase {
            PersonalReaderCase(number:number,court_name:"Synthetic court",instance:"test",next_hearing:hearing)
        }
        let cases=[row("previous","2026-12-31 23:59"),row("first","2027-01-01"),
                   row("middle","2027-01-15 09:00"),row("last-date-only","2027-01-31"),
                   row("last-timed","2027-01-31 23:59"),row("next","2027-02-01 00:00"),
                   row("unknown",""),row("invalid","2027-01-32")]
        let month=PersonalAgenda.build(cases:cases,period:.thisMonth,now:now)
        XCTAssertEqual(month.days.map { PersonalAgenda.dateText($0.day) },["01.01.2027","15.01.2027","31.01.2027"])
        XCTAssertEqual(month.count,4)
        XCTAssertEqual(month.days.last?.cases.map { $0.number },["last-timed","last-date-only"])
        XCTAssertEqual(month.withoutDate,2)
        XCTAssertEqual(month.pastDate,1)
        let midMonth=try XCTUnwrap(ISO8601DateFormatter().date(from:"2027-01-20T09:00:00Z"))
        let later=PersonalAgenda.build(cases:cases,period:.thisMonth,now:midMonth)
        XCTAssertEqual(later.count,4)
        XCTAssertEqual(later.pastDate,3)
        XCTAssertEqual(PersonalAgenda.build(cases:cases,period:.upcoming,now:midMonth).count,3)
    }

    func testPersonalAgendaLeapFebruaryMonth() throws {
        let now=try XCTUnwrap(ISO8601DateFormatter().date(from:"2028-02-14T09:00:00Z"))
        func row(_ number:String,_ hearing:String) -> PersonalReaderCase {
            PersonalReaderCase(number:number,court_name:"Synthetic court",instance:"test",next_hearing:hearing)
        }
        let cases=[row("prior","2028-01-31"),row("first","2028-02-01"),
                   row("last","2028-02-29 23:59"),row("next","2028-03-01"),
                   row("invalid","2028-02-30")]
        let month=PersonalAgenda.build(cases:cases,period:.thisMonth,now:now)
        XCTAssertEqual(month.days.map { PersonalAgenda.dateText($0.day) },["01.02.2028","29.02.2028"])
        XCTAssertEqual(month.count,2)
        XCTAssertEqual(month.withoutDate,1)
        XCTAssertEqual(month.pastDate,2)
    }

    func testPersonalHearingStrictCourtWallClockDates() throws {
        let local=try XCTUnwrap(PersonalHearingDate.parse("2026-12-23 00:00"))
        // This is the sortable representation only, not the actual court instant.
        let instant=try XCTUnwrap(ISO8601DateFormatter().date(from:"2026-12-22T21:00:00Z"))
        XCTAssertEqual(local.date,instant)
        XCTAssertTrue(local.hasKnownTime)
        let dateOnly=try XCTUnwrap(PersonalHearingDate.parse("23.12.2026"))
        XCTAssertEqual(dateOnly.date,local.date)
        XCTAssertFalse(dateOnly.hasKnownTime)
        XCTAssertEqual(PersonalHearingDate.parse("2026-12-23T00:00:00")?.date,instant)
        XCTAssertNotNil(PersonalHearingDate.parse("29.02.2028 09:30:59"))
        XCTAssertNotNil(PersonalHearingDate.parse("1.2.2027 9:05"))
        for raw in ["29.02.2027","31.02.2028","2026-12-23 24:00","2026-12-23 09:60",
                    "2026-12-23 09:00:60","2026-12-23T00:00:00Z","2026-12-23 00:00+05:00",
                    "2026/12/23","23.12.2026 10:00 выезд","0000-01-01",""] {
            XCTAssertNil(PersonalHearingDate.parse(raw),raw)
        }
        // Court timezone is unknown. A historical Moscow DST gap must not
        // reject or shift the same court-local wall-clock value.
        let old=try XCTUnwrap(PersonalHearingDate.parse("2011-03-27 02:30"))
        XCTAssertEqual(PersonalAgenda.dateText(old.date),"27.03.2011")
        XCTAssertEqual(PersonalAgenda.timeText(old.date),"02:30")
    }

    func testAuthenticatedV3CannotCarryExtraOrInvalidFields() throws {
        let (pair,original,now,code,_)=try values()
        let fixtureData=try fixture()
        let base=try XCTUnwrap(fixtureData["plaintext"] as? [String:Any])
        let items=try XCTUnwrap(URLComponents(string:code)?.queryItems)
        let encoded=try XCTUnwrap(items.first(where: { $0.name=="k" })?.value)
        let keyData=try XCTUnwrap(Data(base64Encoded:encoded.replacingOccurrences(of:"-",with:"+")
            .replacingOccurrences(of:"_",with:"/")+"="))
        let key=SymmetricKey(data:keyData)
        let uploadID=try XCTUnwrap(base["upload_id"] as? String)
        let aad=Data(("courtmon-personal/3|"+pair.node+"|"+uploadID).utf8)
        func sealed(_ payload:[String:Any]) throws -> Data {
            var envelope=original
            var rows=try XCTUnwrap(envelope["items"] as? [[String:Any]])
            let box=try AES.GCM.seal(data(payload),using:key,authenticating:aad)
            let blob=try XCTUnwrap(box.combined)
            rows[0]["blob_b64"]=blob.base64EncodedString()
            rows[0]["sha256"]=SHA256.hash(data:blob).map { String(format:"%02x",$0) }.joined()
            envelope["items"]=rows
            return try data(envelope)
        }
        var invalid=base
        invalid["documents"]=["synthetic-forbidden"]
        XCTAssertThrowsError(try PersonalReaderProtocol.decode(sealed(invalid),pair:pair,previous:nil,now:now))
        let baseRows=try XCTUnwrap(base["cases"] as? [[String:Any]])
        for (field,value) in [("local_path","synthetic-path" as Any),("client","synthetic-name" as Any),
                              ("next_hearing",42 as Any),("court_name",String(repeating:"x",count:513) as Any)] {
            var rows=baseRows
            rows[0][field]=value
            invalid=base; invalid["cases"]=rows
            XCTAssertThrowsError(try PersonalReaderProtocol.decode(sealed(invalid),pair:pair,previous:nil,now:now),field)
        }
        // Invalid hearing format alone does not hide an otherwise valid case;
        // the agenda marks it unrecognized and never invents a date.
        var validRows=baseRows;validRows[0]["next_hearing"]="2026-02-31 00:00"
        var valid=base;valid["cases"]=validRows
        let result=try PersonalReaderProtocol.decode(sealed(valid),pair:pair,previous:nil,now:now)
        let snapshot=try XCTUnwrap(result.snapshot)
        XCTAssertEqual(snapshot.cases.count,1)
        XCTAssertEqual(PersonalAgenda.build(cases:snapshot.cases,period:.upcoming,now:now).withoutDate,1)
    }
}
