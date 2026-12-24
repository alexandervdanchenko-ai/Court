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
}
