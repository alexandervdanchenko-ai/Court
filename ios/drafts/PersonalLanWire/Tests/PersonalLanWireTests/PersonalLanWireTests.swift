import CryptoKit
import Foundation
import XCTest
@testable import PersonalLanWireDraft

final class PersonalLanWireTests:XCTestCase {
    private func fixture() throws -> [String:Any] {
        let path=try XCTUnwrap(Bundle.module.url(forResource:"personal_lan_v5_synthetic",withExtension:"json",subdirectory:"Fixtures"))
        return try XCTUnwrap(JSONSerialization.jsonObject(with:Data(contentsOf:path)) as? [String:Any])
    }
    private func body(_ fixture:[String:Any],_ field:String) throws -> Data {
        try JSONSerialization.data(withJSONObject: XCTUnwrap(fixture[field]))
    }
    private func invite(_ f:[String:Any]) throws -> EphemeralLanInvite {
        try EphemeralLanInvite(code:XCTUnwrap(f["code"] as? String))
    }
    private func session(_ f:[String:Any],details:Bool=true) throws -> EphemeralLanSession {
        try invite(f).claimed(response:body(f,"claim"),consented:true,publicDetails:details)
    }

    func testRealPcDispatchFixtureV4V5AndExplicitConsent() throws {
        let f=try fixture(),qr=try invite(f),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        XCTAssertEqual(qr.origin.absoluteString,"https://192.168.10.2:8799")
        XCTAssertEqual(qr.spkiSHA256,String(repeating:"a",count:64))
        XCTAssertThrowsError(try qr.claimed(response:body(f,"claim"),consented:false,publicDetails:true))
        var basic=try session(f,details:false)
        XCTAssertEqual(try basic.decode(body(f,"envelope4"),now:now).version,4)
        XCTAssertThrowsError(try basic.decode(body(f,"envelope5"),now:now))
        var full=try session(f)
        let v4=try full.decode(body(f,"envelope4"),now:now)
        XCTAssertEqual(v4.version,4)
        XCTAssertNil(v4.cases.first?.details)
        let v5=try full.decode(body(f,"envelope5"),now:now)
        XCTAssertEqual(v5.version,5)
        XCTAssertEqual(v5.cases.count,2)
        XCTAssertEqual(v5.cases[0].details?.hearingType,"preliminary")
        XCTAssertEqual(v5.cases[0].details?.plaintiffs,["Synthetic Plaintiff"])
        XCTAssertNil(v5.cases[1].details)
        XCTAssertEqual(v5.accessUntil-now,60)
        XCTAssertEqual(v5.ownerUntil-now,7200)
        XCTAssertThrowsError(try full.decode(body(f,"envelope4"),now:now)) { XCTAssertEqual($0 as? EphemeralLanWireError,.rollback) }
        full.revoke()
        XCTAssertThrowsError(try full.decode(body(f,"envelope5"),now:now)) { XCTAssertEqual($0 as? EphemeralLanWireError,.accessDenied) }
    }

    func testQrPrivateCanonicalIpv4AndNoStoredOrV3Code() throws {
        let f=try fixture(),code=try XCTUnwrap(f["code"] as? String)
        let c=try XCTUnwrap(URLComponents(string:code))
        func changed(_ key:String,_ value:String) throws -> String {
            var copy=c
            copy.queryItems=copy.queryItems?.map{ $0.name==key ? URLQueryItem(name:key,value:value) : $0 }
            return try XCTUnwrap(copy.string)
        }
        for origin in ["https://8.8.8.8:8799","https://router.local:8799","https://192.168.00.2:8799",
                       "https://192.168.10.2","http://192.168.10.2:8799","https://192.168.10.2:8799/path"] {
            XCTAssertThrowsError(try EphemeralLanInvite(code:changed("r",origin)),origin)
        }
        XCTAssertThrowsError(try EphemeralLanInvite(code:changed("v","3")))
        XCTAssertThrowsError(try EphemeralLanInvite(code:changed("t","pl1_"+String(repeating:"A",count:43))))
        XCTAssertThrowsError(try EphemeralLanInvite(code:changed("fp","not-a-pin")))
        XCTAssertThrowsError(try EphemeralLanInvite(code:code+"&v=4"))
        let qr=try invite(f),token=try XCTUnwrap((f["claim"] as? [String:String])?["token"])
        let duplicate=Data(("{\"token\":\""+token+"\",\"to\\u006ben\":\""+token+"\"}").utf8)
        XCTAssertThrowsError(try qr.claimed(response:duplicate,consented:true,publicDetails:true))
    }

    func testExpiredGrantAndAuthenticationAndPublicDetailFieldTampering() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        var s=try session(f)
        XCTAssertThrowsError(try s.decode(body(f,"envelope4"),now:now+60)) { XCTAssertEqual($0 as? EphemeralLanWireError,.accessDenied) }
        s=try session(f)
        var env=try XCTUnwrap(f["envelope5"] as? [String:Any])
        var rows=try XCTUnwrap(env["items"] as? [[String:Any]])
        rows[0]["sha256"]=String(repeating:"0",count:64);env["items"]=rows
        XCTAssertThrowsError(try s.decode(JSONSerialization.data(withJSONObject:env),now:now))
        // Valid synthetic fixture still works after rejection; no cursor advance.
        XCTAssertEqual(try s.decode(body(f,"envelope5"),now:now).version,5)
        var extended=try XCTUnwrap(f["envelope5"] as? [String:Any])
        var access=try XCTUnwrap(extended["access"] as? [String:Any]);access["subscription_until"]=now+7201
        extended["access"]=access
        XCTAssertThrowsError(try s.decode(JSONSerialization.data(withJSONObject:extended),now:now))
        // Authenticated malicious projection must still be rejected.
        var payload=try XCTUnwrap(f["plaintext5"] as? [String:Any])
        var cases=try XCTUnwrap(payload["cases"] as? [[String:Any]])
        var details=try XCTUnwrap(cases[0]["details"] as? [String:Any])
        details["passport"]="SYNTHETIC_FORBIDDEN";cases[0]["details"]=details;payload["cases"]=cases
        let code=try XCTUnwrap(f["code"] as? String),url=try XCTUnwrap(URLComponents(string:code))
        let encoded=try XCTUnwrap(url.queryItems?.first(where:{$0.name=="k"})?.value)
        let keyData=try XCTUnwrap(Data(base64Encoded:encoded.replacingOccurrences(of:"-",with:"+").replacingOccurrences(of:"_",with:"/")+"="))
        let id=try XCTUnwrap(payload["upload_id"] as? String),node=try XCTUnwrap(payload["node"] as? String)
        let box=try AES.GCM.seal(JSONSerialization.data(withJSONObject:payload),using:SymmetricKey(data:keyData),
                                authenticating:Data(("courtmon-personal/3|"+node+"|"+id).utf8))
        let blob=try XCTUnwrap(box.combined)
        var altered=try XCTUnwrap(f["envelope5"] as? [String:Any]);var alteredRows=try XCTUnwrap(altered["items"] as? [[String:Any]])
        alteredRows[0]["blob_b64"]=blob.base64EncodedString()
        alteredRows[0]["sha256"]=SHA256.hash(data:blob).map{String(format:"%02x",$0)}.joined()
        altered["items"]=alteredRows
        var fresh=try session(f)
        XCTAssertThrowsError(try fresh.decode(JSONSerialization.data(withJSONObject:altered),now:now))
        XCTAssertEqual(try fresh.decode(body(f,"envelope5"),now:now).version,5)
    }
    func testPresentationUsesOnlyScopedLatestForegroundSnapshot() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        var s=try session(f)
        let v4=try s.decode(body(f,"envelope4"),now:now,uptime:100)
        let base=try s.presentation(at:0,in:v4,now:now,uptime:100,foreground:true)
        XCTAssertTrue(base.plaintiffs.isEmpty)
        XCTAssertTrue(base.defendants.isEmpty)
        XCTAssertEqual(base.eventType,"Вид мероприятия не указан")
        let v5=try s.decode(body(f,"envelope5"),now:now,uptime:101)
        let card=try s.presentation(at:0,in:v5,now:now,uptime:102,foreground:true)
        XCTAssertEqual(card.number,"SYN-1")
        XCTAssertEqual(card.court,"Synthetic Court")
        XCTAssertEqual(card.instance,"First")
        XCTAssertEqual(card.eventType,"Предварительное заседание")
        XCTAssertEqual(card.hearingDate,"15.01.2027")
        XCTAssertEqual(card.hearingTime,"10:30")
        XCTAssertEqual(card.room,"SYN_ROOM")
        XCTAssertEqual(card.plaintiffs,["Synthetic Plaintiff"])
        XCTAssertEqual(card.defendants,["Synthetic Defendant"])
        XCTAssertEqual(card.officialURL?.absoluteString,"https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef")
        XCTAssertFalse(card.description.contains("Synthetic Plaintiff"))
        let absent=try s.presentation(at:1,in:v5,now:now,uptime:102,foreground:true)
        XCTAssertNil(absent.officialURL)
        XCTAssertEqual(absent.hearingDate,"Дата не указана")
        XCTAssertEqual(absent.hearingTime,"Время не указано")
        XCTAssertEqual(absent.room,"Зал не указан")
        XCTAssertThrowsError(try s.presentation(at:0,in:v4,now:now,uptime:102,foreground:true))
        XCTAssertThrowsError(try s.presentation(at:0,in:v5,now:now,uptime:102,foreground:false))
        XCTAssertThrowsError(try s.presentation(at:0,in:v5,now:now,uptime:102,foreground:true))
        let wall=try s.decode(body(f,"envelope5"),now:now,uptime:101)
        XCTAssertThrowsError(try s.presentation(at:0,in:wall,now:now+60,uptime:102,foreground:true))
        let monotonic=try s.decode(body(f,"envelope5"),now:now,uptime:101)
        XCTAssertThrowsError(try s.presentation(at:0,in:monotonic,now:now,uptime:161,foreground:true))
        let backwardWall=try s.decode(body(f,"envelope5"),now:now,uptime:101)
        XCTAssertThrowsError(try s.presentation(at:0,in:backwardWall,now:now-1,uptime:102,foreground:true))
        let backwardUptime=try s.decode(body(f,"envelope5"),now:now,uptime:101)
        XCTAssertThrowsError(try s.presentation(at:0,in:backwardUptime,now:now,uptime:100,foreground:true))
        let current=try s.decode(body(f,"envelope5"),now:now,uptime:102)
        var other=try session(f)
        let otherSnapshot=try other.decode(body(f,"envelope5"),now:now,uptime:101)
        XCTAssertThrowsError(try s.presentation(at:0,in:otherSnapshot,now:now,uptime:102,foreground:true))
        XCTAssertThrowsError(try s.decode(Data("invalid".utf8),now:now,uptime:103))
        XCTAssertThrowsError(try s.presentation(at:0,in:current,now:now,uptime:103,foreground:true))
        let refreshed=try s.decode(body(f,"envelope5"),now:now,uptime:104)
        s.revoke()
        XCTAssertThrowsError(try s.presentation(at:0,in:refreshed,now:now,uptime:105,foreground:true))
    }

    func testPurePresentationPartialNamesAndNoInventedMidnight() {
        let detail=EphemeralLanPublicDetails(hearingType:"conversation",hearingDate:"2027-01-15",hearingTime:nil,
            room:"",plaintiffs:["Synthetic A","Synthetic B"],defendants:[],participantsComplete:false,
            plaintiffTotal:4,defendantTotal:nil)
        let record=EphemeralLanCase(number:"SYN",courtName:"Court",instance:"First",nextHearing:"2027-01-15 00:00",
                                    caseRef:nil,publicURL:"https://evil.invalid/",uid:nil,details:detail)
        let p=EphemeralLanPublicCardPresentation(record:record,detailsAllowed:true)
        XCTAssertEqual(p.eventType,"Беседа")
        XCTAssertEqual(p.hearingTime,"Время не указано")
        XCTAssertEqual(p.plaintiffs,["Synthetic A","Synthetic B"])
        XCTAssertTrue(p.participantsNote.contains("2 из 4"))
        XCTAssertTrue(p.defendantsPlaceholder.contains("Нет полной"))
        XCTAssertNil(p.officialURL)
        let restricted=EphemeralLanPublicCardPresentation(record:record,detailsAllowed:false)
        XCTAssertTrue(restricted.plaintiffs.isEmpty)
        XCTAssertTrue(restricted.defendants.isEmpty)
        XCTAssertEqual(restricted.hearingTime,"Время не указано")
        let midnight=EphemeralLanPublicDetails(hearingType:"hearing",hearingDate:"2027-01-15",hearingTime:"00:00",
            room:"",plaintiffs:[],defendants:[],participantsComplete:true,plaintiffTotal:0,defendantTotal:0)
        let exact=EphemeralLanCase(number:"SYN",courtName:"Court",instance:"First",nextHearing:"2027-01-15",
                                  caseRef:nil,publicURL:nil,uid:nil,details:midnight)
        XCTAssertEqual(EphemeralLanPublicCardPresentation(record:exact,detailsAllowed:true).hearingTime,"00:00")
    }

    private func evidence(_ plan:EphemeralLanRequestPlan,status:Int=200,body:Data,
                          url:URL?=nil,redirected:Bool=false,authenticated:Bool=true,
                          pin:String?=nil,contentType:String="application/json") -> EphemeralLanResponseEvidence {
        EphemeralLanResponseEvidence(requestID:plan.id,generation:plan.generation,effectiveURL:url ?? plan.url,
            wasRedirected:redirected,authenticatedPeer:authenticated,peerSPKI:pin ?? plan.pin,
            status:status,contentType:contentType,body:body)
    }

    private func pairedFlow(_ f:[String:Any],details:Bool=true) throws -> EphemeralLanRequestFlow {
        var flow=EphemeralLanRequestFlow()
        let plan=try flow.beginPair(invite(f),consented:true,publicDetails:details,uptime:100,foreground:true)
        let now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        let result=try flow.accept(evidence(plan,body:body(f,"claim")),now:now,uptime:101,foreground:true)
        guard case .paired=result else { XCTFail("Expected pair result");return flow }
        return flow
    }

    func testRequestPlansExactPCContractAndScope() throws {
        let f=try fixture(),qr=try invite(f),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        var flow=EphemeralLanRequestFlow()
        XCTAssertThrowsError(try flow.beginPair(qr,consented:false,publicDetails:true,uptime:100,foreground:true))
        let plan=try flow.beginPair(qr,consented:true,publicDetails:true,uptime:100,foreground:true)
        XCTAssertEqual(plan.method,"POST")
        XCTAssertTrue(plan.body.isEmpty)
        XCTAssertEqual(plan.url.absoluteString,qr.origin.absoluteString+"/api/personal/pair")
        let fields=plan.headersForPinnedAdapter()
        let code=try XCTUnwrap(f["code"] as? String),parts=try XCTUnwrap(URLComponents(string:code))
        let inviteToken=try XCTUnwrap(parts.queryItems?.first(where:{$0.name=="t"})?.value)
        XCTAssertEqual(fields["Authorization"],"Bearer "+inviteToken)
        XCTAssertEqual(fields["X-CourtMon-Install-Id"],qr.device)
        XCTAssertEqual(fields["X-CourtMon-Snapshot-Schema"],"4")
        XCTAssertEqual(fields["Content-Length"],"0")
        XCTAssertEqual(Set(fields.keys),Set(["Authorization","X-CourtMon-Install-Id","X-CourtMon-Snapshot-Schema","Content-Length","Accept","Cache-Control"]))
        XCTAssertFalse(plan.debugDescription.contains(inviteToken))
        XCTAssertThrowsError(try flow.beginPair(qr,consented:true,publicDetails:true,uptime:101,foreground:true))
        _=try flow.accept(evidence(plan,body:body(f,"claim")),now:now,uptime:101,foreground:true)
        let read=try flow.beginSnapshot(uptime:102,foreground:true)
        XCTAssertEqual(read.method,"GET")
        XCTAssertEqual(read.url.absoluteString,qr.origin.absoluteString+"/api/personal/snapshot?node_id="+qr.node+"&after=0")
        XCTAssertTrue(read.body.isEmpty)
        let claim=try XCTUnwrap((f["claim"] as? [String:String])?["token"])
        XCTAssertEqual(read.headersForPinnedAdapter()["Authorization"],"Bearer "+claim)
        XCTAssertEqual(read.headersForPinnedAdapter()["X-CourtMon-Snapshot-Schema"],"5")
        XCTAssertThrowsError(try flow.beginSnapshot(uptime:103,foreground:true))
        var basic=try pairedFlow(f,details:false)
        let basicRead=try basic.beginSnapshot(uptime:102,foreground:true)
        XCTAssertEqual(basicRead.headersForPinnedAdapter()["X-CourtMon-Snapshot-Schema"],"4")
        XCTAssertThrowsError(try basic.accept(evidence(basicRead,body:body(f,"envelope5")),now:now,uptime:103,foreground:true))
    }

    func testResponseOriginPinRedirectStatusAndPairNotRetried() throws {
        let f=try fixture(),qr=try invite(f),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        for mode in ["redirect","wrongOrigin","wrongPath","wrongPin","unverifiedPeer","wrongContentType","slow"] {
            var flow=EphemeralLanRequestFlow()
            let plan=try flow.beginPair(qr,consented:true,publicDetails:true,uptime:100,foreground:true)
            let url=mode=="wrongOrigin" ? URL(string:"https://192.168.10.3:8799/api/personal/pair") :
                mode=="wrongPath" ? URL(string:qr.origin.absoluteString+"/api/personal/other") : nil
            let e=evidence(plan,body:try body(f,"claim"),url:url,redirected:mode=="redirect",
                           authenticated:mode != "unverifiedPeer",pin:mode=="wrongPin" ? String(repeating:"b",count:64) : nil,
                           contentType:mode=="wrongContentType" ? "text/html" : "application/json")
            XCTAssertThrowsError(try flow.accept(e,now:now,uptime:mode=="slow" ? 116:101,foreground:true),mode)
            XCTAssertThrowsError(try flow.beginSnapshot(uptime:120,foreground:true),mode)
            XCTAssertThrowsError(try flow.beginPair(qr,consented:true,publicDetails:true,uptime:120,foreground:true),mode)
        }
        for status in [401,403] {
            var flow=try pairedFlow(f)
            let plan=try flow.beginSnapshot(uptime:102,foreground:true)
            XCTAssertThrowsError(try flow.accept(evidence(plan,status:status,body:Data("{}".utf8)),now:now,uptime:103,foreground:true)) {
                XCTAssertEqual($0 as? EphemeralLanFlowError,.accessDenied)
            }
            XCTAssertThrowsError(try flow.beginSnapshot(uptime:110,foreground:true))
        }
        for status in [422,503] {
            var flow=try pairedFlow(f)
            let plan=try flow.beginSnapshot(uptime:102,foreground:true)
            XCTAssertThrowsError(try flow.accept(evidence(plan,status:status,body:Data("{}".utf8)),now:now,uptime:103,foreground:true)) {
                XCTAssertEqual($0 as? EphemeralLanFlowError,.unavailable)
            }
            XCTAssertThrowsError(try flow.beginSnapshot(uptime:104,foreground:true)) {
                XCTAssertEqual($0 as? EphemeralLanFlowError,.rateLimited)
            }
            _=try flow.beginSnapshot(uptime:107,foreground:true) // explicit caller action only
        }
    }

    func testCardSnapshotFormationIsNotCourtCheckAndRequiresCurrentLease() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        var flow=try pairedFlow(f)
        let request=try flow.beginSnapshot(uptime:102,foreground:true)
        let result=try flow.accept(evidence(request,body:body(f,"envelope5")),now:now,uptime:103,foreground:true)
        guard case .snapshot(let snapshot)=result else { return XCTFail("Expected snapshot") }
        XCTAssertEqual(snapshot.generated,1799999997)
        XCTAssertNotEqual(snapshot.generated,snapshot.checkedAt)
        let card=try flow.presentation(at:0,in:snapshot,now:now,uptime:104,foreground:true)
        XCTAssertEqual(card.snapshotGeneratedUTC,"15.01.2027 07:59:57 UTC")
        XCTAssertTrue(card.sourceNote.contains("Дата проверки сайта суда не передана"))
        let unleased=EphemeralLanPublicCardPresentation(record:snapshot.cases[0],detailsAllowed:false)
        XCTAssertEqual(unleased.snapshotGeneratedUTC,"Время формирования не передано")
        XCTAssertTrue(unleased.sourceNote.contains("не подтверждает актуальность"))
        XCTAssertThrowsError(try flow.presentation(at:0,in:snapshot,now:now,uptime:163,foreground:true))
    }

    func testStaleGenerationAndElapsedLease() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        var flow=try pairedFlow(f)
        let old=try flow.beginSnapshot(uptime:102,foreground:true)
        flow.suspend()
        let fresh=try flow.beginSnapshot(uptime:107,foreground:true)
        XCTAssertThrowsError(try flow.accept(evidence(old,body:body(f,"envelope4")),now:now,uptime:108,foreground:true)) {
            XCTAssertEqual($0 as? EphemeralLanFlowError,.staleResponse)
        }
        let result=try flow.accept(evidence(fresh,body:body(f,"envelope5")),now:now,uptime:112,foreground:true)
        guard case .snapshot(let snapshot)=result else { return XCTFail("Expected snapshot") }
        let card=try flow.presentation(at:0,in:snapshot,now:now,uptime:113,foreground:true)
        XCTAssertEqual(card.plaintiffs,["Synthetic Plaintiff"])
        // 5 seconds elapsed in request shortens the 60-second grant to 55.
        _=try flow.presentation(at:0,in:snapshot,now:now,uptime:166,foreground:true)
        XCTAssertThrowsError(try flow.presentation(at:0,in:snapshot,now:now,uptime:167,foreground:true))
        var next=try pairedFlow(f)
        let read=try next.beginSnapshot(uptime:102,foreground:true)
        XCTAssertThrowsError(try next.accept(evidence(read,body:body(f,"envelope5")),now:now,uptime:101,foreground:true))
        XCTAssertThrowsError(try next.beginSnapshot(uptime:110,foreground:true))
        var backwards=try pairedFlow(f)
        XCTAssertThrowsError(try backwards.beginSnapshot(uptime:99,foreground:true))
        XCTAssertThrowsError(try backwards.beginSnapshot(uptime:110,foreground:true))
        var oversized=try pairedFlow(f)
        let over=try oversized.beginSnapshot(uptime:102,foreground:true)
        XCTAssertThrowsError(try oversized.accept(evidence(over,body:Data(repeating:0,count:EphemeralLanRequestFlow.maxSnapshotBytes+1)),now:now,uptime:103,foreground:true))

    }


    func testTransportDeadlineReleasesPendingButNotOlderPresentation() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        var flow=try pairedFlow(f)
        let first=try flow.beginSnapshot(uptime:102,foreground:true)
        let result=try flow.accept(evidence(first,body:body(f,"envelope5")),now:now,uptime:103,foreground:true)
        guard case .snapshot(let snapshot)=result else { return XCTFail("Expected initial snapshot") }
        _=try flow.presentation(at:0,in:snapshot,now:now,uptime:104,foreground:true)
        let lost=try flow.beginSnapshot(uptime:107,foreground:true)
        XCTAssertThrowsError(try flow.fail(requestID:lost.id,generation:lost.generation,reason:.deadline,uptime:121,foreground:true)) {
            XCTAssertEqual($0 as? EphemeralLanFlowError,.deadlineNotReached)
        }
        XCTAssertThrowsError(try flow.beginSnapshot(uptime:121,foreground:true)) {
            XCTAssertEqual($0 as? EphemeralLanFlowError,.busy)
        }
        XCTAssertEqual(try flow.fail(requestID:lost.id,generation:lost.generation,reason:.deadline,uptime:122,foreground:true),.unavailable)
        XCTAssertThrowsError(try flow.presentation(at:0,in:snapshot,now:now,uptime:122,foreground:true))
        let retry=try flow.beginSnapshot(uptime:122,foreground:true)
        XCTAssertNotEqual(retry.generation,lost.generation)
        XCTAssertEqual(retry.url,lost.url)
        XCTAssertEqual(retry.pin,lost.pin)
        XCTAssertThrowsError(try flow.fail(requestID:lost.id,generation:lost.generation,reason:.peerAuthenticationFailed,uptime:123,foreground:true)) {
            XCTAssertEqual($0 as? EphemeralLanFlowError,.staleResponse)
        }
        XCTAssertThrowsError(try flow.accept(evidence(lost,body:body(f,"envelope5")),now:now,uptime:123,foreground:true)) {
            XCTAssertEqual($0 as? EphemeralLanFlowError,.staleResponse)
        }
        let fresh=try flow.accept(evidence(retry,body:body(f,"envelope5")),now:now,uptime:123,foreground:true)
        guard case .snapshot(let updated)=fresh else { return XCTFail("Expected retry snapshot") }
        _=try flow.presentation(at:0,in:updated,now:now,uptime:124,foreground:true)
    }

    func testTransportFailuresDoNotReuseQROrBypassRateOrTrust() throws {
        let f=try fixture(),qr=try invite(f)
        var pairing=EphemeralLanRequestFlow()
        let claim=try pairing.beginPair(qr,consented:true,publicDetails:true,uptime:100,foreground:true)
        XCTAssertEqual(try pairing.fail(requestID:claim.id,generation:claim.generation,reason:.unavailable,uptime:101,foreground:true),.unavailable)
        XCTAssertThrowsError(try pairing.beginPair(qr,consented:true,publicDetails:true,uptime:106,foreground:true)) {
            XCTAssertEqual($0 as? EphemeralLanFlowError,.reusedInvite)
        }

        for reason in [EphemeralLanTransportFailure.unavailable,.cancelled] {
            var flow=try pairedFlow(f)
            let read=try flow.beginSnapshot(uptime:102,foreground:true)
            XCTAssertEqual(try flow.fail(requestID:read.id,generation:read.generation,reason:reason,uptime:103,foreground:true),
                           reason == .cancelled ? .cancelled : .unavailable)
            XCTAssertThrowsError(try flow.beginSnapshot(uptime:104,foreground:true)) {
                XCTAssertEqual($0 as? EphemeralLanFlowError,.rateLimited)
            }
            let retry=try flow.beginSnapshot(uptime:107,foreground:true)
            XCTAssertEqual(retry.url,read.url)
            XCTAssertEqual(retry.pin,read.pin)
        }
        for foreground in [true,false] {
            var flow=try pairedFlow(f)
            let read=try flow.beginSnapshot(uptime:102,foreground:true)
            XCTAssertEqual(try flow.fail(requestID:read.id,generation:read.generation,reason:.peerAuthenticationFailed,uptime:103,foreground:foreground),.invalidResponse)
            XCTAssertThrowsError(try flow.beginSnapshot(uptime:110,foreground:true)) {
                XCTAssertEqual($0 as? EphemeralLanFlowError,.inactive)
            }
        }
        var backwards=try pairedFlow(f)
        let read=try backwards.beginSnapshot(uptime:102,foreground:true)
        XCTAssertEqual(try backwards.fail(requestID:read.id,generation:read.generation,reason:.unavailable,uptime:101,foreground:true),.unavailable)
        XCTAssertThrowsError(try backwards.beginSnapshot(uptime:110,foreground:true))
    }

    func testOfficialCardActionRequiresExplicitTapAndCurrentLease() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        var flow=try pairedFlow(f)
        let read=try flow.beginSnapshot(uptime:102,foreground:true)
        let result=try flow.accept(evidence(read,body:body(f,"envelope5")),now:now,uptime:103,foreground:true)
        guard case .snapshot(let current)=result else { return XCTFail("Expected snapshot") }

        XCTAssertThrowsError(try flow.officialCardAction(at:0,in:current,now:now,uptime:104,foreground:true,explicitUserTap:false)) {
            XCTAssertEqual($0 as? EphemeralLanOfficialCardActionError,.userTapRequired)
        }
        let decision=try flow.officialCardAction(at:0,in:current,now:now,uptime:104,foreground:true,explicitUserTap:true)
        XCTAssertEqual(decision.destination.absoluteString,"https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef")
        XCTAssertFalse(String(reflecting:decision).contains("kad.arbitr.ru"))
        XCTAssertThrowsError(try flow.officialCardAction(at:1,in:current,now:now,uptime:104,foreground:true,explicitUserTap:true)) {
            XCTAssertEqual($0 as? EphemeralLanOfficialCardActionError,.linkUnavailable)
        }

        let fresh=try flow.beginSnapshot(uptime:107,foreground:true)
        XCTAssertThrowsError(try flow.officialCardAction(at:0,in:current,now:now,uptime:107,foreground:true,explicitUserTap:true)) {
            XCTAssertEqual($0 as? EphemeralLanFlowError,.busy)
        }
        let refresh=try flow.accept(evidence(fresh,body:body(f,"envelope5")),now:now,uptime:108,foreground:true)
        guard case .snapshot(let latest)=refresh else { return XCTFail("Expected refreshed snapshot") }
        XCTAssertThrowsError(try flow.officialCardAction(at:0,in:current,now:now,uptime:109,foreground:true,explicitUserTap:true))
        _=try flow.officialCardAction(at:0,in:latest,now:now,uptime:109,foreground:true,explicitUserTap:true)
        XCTAssertThrowsError(try flow.officialCardAction(at:0,in:latest,now:now,uptime:109,foreground:false,explicitUserTap:true))
        XCTAssertThrowsError(try flow.officialCardAction(at:0,in:latest,now:now,uptime:110,foreground:true,explicitUserTap:true))
    }

    func testOfficialCardActionFailsAfterExpiryFailureOrRevocation() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        for mode in ["expiry","failure","denial","disconnect"] {
            var flow=try pairedFlow(f)
            let read=try flow.beginSnapshot(uptime:102,foreground:true)
            let result=try flow.accept(evidence(read,body:body(f,"envelope5")),now:now,uptime:103,foreground:true)
            guard case .snapshot(let current)=result else { return XCTFail("Expected snapshot") }
            if mode=="failure" || mode=="denial" {
                let next=try flow.beginSnapshot(uptime:107,foreground:true)
                if mode=="failure" {
                    _=try flow.fail(requestID:next.id,generation:next.generation,reason:.unavailable,uptime:108,foreground:true)
                } else {
                    XCTAssertThrowsError(try flow.accept(evidence(next,status:403,body:Data("{}".utf8)),now:now,uptime:108,foreground:true))
                }
            } else if mode=="disconnect" {
                flow.disconnect()
            }
            XCTAssertThrowsError(try flow.officialCardAction(at:0,in:current,now:now,
                                                              uptime:mode=="expiry" ? 163:109,
                                                              foreground:true,explicitUserTap:true),mode)
        }
    }

    func testCalendarUsesVerifiedFixtureAndCurrentFlowLease() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        var flow=try pairedFlow(f)
        let read=try flow.beginSnapshot(uptime:102,foreground:true)
        let result=try flow.accept(evidence(read,body:body(f,"envelope5")),now:now,uptime:103,foreground:true)
        guard case .snapshot(let current)=result else { return XCTFail("Expected snapshot") }

        let calendar=try flow.calendar(in:current,fromDay:"2027-01-15",throughDay:"2027-01-15",
                                       now:now,uptime:104,foreground:true)
        XCTAssertEqual(calendar.days.count,1)
        XCTAssertEqual(calendar.undatedCount,1)
        let day=try XCTUnwrap(calendar.days.first)
        XCTAssertEqual(day.day,"2027-01-15")
        XCTAssertEqual(day.entries.count,1)
        let entry=try XCTUnwrap(day.entries.first)
        XCTAssertEqual(entry.snapshotIndex,0)
        XCTAssertEqual(entry.number,"SYN-1")
        XCTAssertEqual(entry.court,"Synthetic Court")
        XCTAssertEqual(entry.instance,"First")
        XCTAssertEqual(entry.eventType,"Предварительное заседание")
        XCTAssertEqual(entry.clock,"10:30")
        XCTAssertEqual(entry.room,"SYN_ROOM")
        XCTAssertFalse(String(reflecting:entry).contains("SYN-1"))
        // Open a selected row only by re-resolving its index with the same
        // live snapshot; no stale presentation or independent URL.
        let card=try flow.presentation(at:entry.snapshotIndex,in:current,now:now,uptime:104,foreground:true)
        XCTAssertEqual(card.number,entry.number)
        let week=try flow.calendar(in:current,fromDay:"2027-01-11",throughDay:"2027-01-17",
                                   now:now,uptime:104,foreground:true)
        XCTAssertEqual(week.days.first?.entries.first?.number,"SYN-1")
        let month=try flow.calendar(in:current,fromDay:"2027-01-01",throughDay:"2027-01-31",
                                    now:now,uptime:104,foreground:true)
        XCTAssertEqual(month.days.first?.entries.first?.number,"SYN-1")
        let empty=try flow.calendar(in:current,fromDay:"2027-02-01",throughDay:"2027-02-28",
                                    now:now,uptime:104,foreground:true)
        XCTAssertTrue(empty.days.isEmpty)
        XCTAssertEqual(empty.undatedCount,1)
        XCTAssertThrowsError(try flow.calendar(in:current,fromDay:"2027-02-30",throughDay:"2027-03-01",
                                                now:now,uptime:104,foreground:true)) {
            XCTAssertEqual($0 as? EphemeralLanCalendarError,.invalidRange)
        }

        let next=try flow.beginSnapshot(uptime:107,foreground:true)
        XCTAssertThrowsError(try flow.calendar(in:current,fromDay:"2027-01-01",throughDay:"2027-01-31",
                                                now:now,uptime:107,foreground:true)) {
            XCTAssertEqual($0 as? EphemeralLanFlowError,.busy)
        }
        let refreshed=try flow.accept(evidence(next,body:body(f,"envelope5")),now:now,uptime:108,foreground:true)
        guard case .snapshot(let latest)=refreshed else { return XCTFail("Expected snapshot") }
        XCTAssertThrowsError(try flow.calendar(in:current,fromDay:"2027-01-01",throughDay:"2027-01-31",
                                                now:now,uptime:109,foreground:true))
        XCTAssertEqual(try flow.calendar(in:latest,fromDay:"2027-01-01",throughDay:"2027-01-31",
                                          now:now,uptime:109,foreground:true).days.count,1)
        XCTAssertThrowsError(try flow.calendar(in:latest,fromDay:"2027-01-01",throughDay:"2027-01-31",
                                                now:now,uptime:109,foreground:false))
        XCTAssertThrowsError(try flow.calendar(in:latest,fromDay:"2027-01-01",throughDay:"2027-01-31",
                                                now:now,uptime:110,foreground:true))
    }

    func testCalendarDateOnlyMidnightAndSameDayDistinctRowsWithoutFabrication() {
        func details(_ day:String?,_ clock:String?,kind:String) -> EphemeralLanPublicDetails {
            EphemeralLanPublicDetails(hearingType:kind,hearingDate:day,hearingTime:clock,
                room:"SYN_ROOM",plaintiffs:["Synthetic A"],defendants:[],participantsComplete:false,
                plaintiffTotal:nil,defendantTotal:nil)
        }
        func row(_ number:String,_ instance:String,_ summary:String,_ detail:EphemeralLanPublicDetails?) -> EphemeralLanCase {
            EphemeralLanCase(number:number,courtName:"Synthetic Court",instance:instance,
                             nextHearing:summary,caseRef:nil,publicURL:nil,uid:nil,details:detail)
        }
        let rows=[
            row("SYN-1","First","2027-01-15 00:00",nil), // legacy unknown
            row("SYN-1","Second","2027-01-15",details("2027-01-15","00:00",kind:"hearing")),
            row("SYN-1","First","2027-01-15 10:30",details("2027-01-15","10:30",kind:"preliminary")),
            row("SYN-2","Third","2027-01-15 10:30",details("2027-01-15","10:30",kind:"conversation")),
            row("SYN-3","First","2027-01-16 12:00",details(nil,nil,kind:"unknown")),
            row("SYN-4","First","2027-01-16",nil)
        ]
        let p=EphemeralLanCalendarPresentation(records:rows,detailsAllowed:true,
                                              fromDay:"2027-01-15",throughDay:"2027-01-16")
        XCTAssertEqual(p.days.map(\.day),["2027-01-15","2027-01-16"])
        XCTAssertEqual(p.days[0].entries.map(\.snapshotIndex),[1,2,3,0])
        XCTAssertEqual(p.days[0].entries.map(\.clock),["00:00","10:30","10:30",nil])
        XCTAssertEqual(p.days[0].entries.map(\.eventType),
                       ["Заседание","Предварительное заседание","Беседа","Вид мероприятия не указан"])
        XCTAssertEqual(p.days[0].entries[0].instance,"Second")
        XCTAssertEqual(p.days[1].entries.first?.snapshotIndex,5)
        XCTAssertNil(p.days[1].entries.first?.clock)
        XCTAssertEqual(p.undatedCount,1) // explicit missing date does not fall back
        XCTAssertFalse(String(reflecting:p).contains("Synthetic"))
        let restricted=EphemeralLanCalendarPresentation(records:rows,detailsAllowed:false,
                                                        fromDay:"2027-01-15",throughDay:"2027-01-16")
        XCTAssertTrue(restricted.days[0].entries.allSatisfy{$0.eventType=="Вид мероприятия не указан"})
        XCTAssertNil(restricted.days[0].entries.first(where:{$0.snapshotIndex==1})?.clock)
    }

    func testCalendarExpiryFailureRevocationAndRollbackCannotReturnRows() throws {
        let f=try fixture(),now=try XCTUnwrap((f["now"] as? NSNumber)?.int64Value)
        for mode in ["expiry","failure","denial","disconnect","monotonic"] {
            var flow=try pairedFlow(f)
            let read=try flow.beginSnapshot(uptime:102,foreground:true)
            let result=try flow.accept(evidence(read,body:body(f,"envelope5")),now:now,uptime:103,foreground:true)
            guard case .snapshot(let current)=result else { return XCTFail("Expected snapshot") }
            if mode=="failure" || mode=="denial" {
                let next=try flow.beginSnapshot(uptime:107,foreground:true)
                if mode=="failure" {
                    _=try flow.fail(requestID:next.id,generation:next.generation,reason:.unavailable,
                                    uptime:108,foreground:true)
                } else {
                    XCTAssertThrowsError(try flow.accept(evidence(next,status:403,body:Data("{}".utf8)),
                                                         now:now,uptime:108,foreground:true))
                }
            } else if mode=="disconnect" {
                flow.disconnect()
            } else if mode=="monotonic" {
                _=try flow.calendar(in:current,fromDay:"2027-01-01",throughDay:"2027-01-31",
                                    now:now,uptime:105,foreground:true)
            }
            let uptime:TimeInterval=mode=="expiry" ? 163 : (mode=="monotonic" ? 104 : 109)
            XCTAssertThrowsError(try flow.calendar(in:current,fromDay:"2027-01-01",throughDay:"2027-01-31",
                                                    now:now,uptime:uptime,foreground:true),mode)
        }
    }
}
