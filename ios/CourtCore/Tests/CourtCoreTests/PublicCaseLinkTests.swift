import Foundation
import XCTest
@testable import CourtCore

final class PublicCaseLinkTests:XCTestCase {
    private let uuid="11111111-2222-3333-4444-555555555555"

    func testOfficialCardAllowlist() {
        let kad="https://kad.arbitr.ru/Card/"+uuid
        let mgs="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/"+uuid
        let rs="https://mos-gorsud.ru/rs/synthetic/services/cases/civil/details/"+uuid
        let sc="https://vsrf.ru/lk/practice/claims/123-45"
        let sud="https://synthetic.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123"
        for valid in [kad,mgs,rs,sc,sud] {
            XCTAssertEqual(PublicCaseLink.canonical(valid),valid)
        }
        XCTAssertEqual(PublicCaseLink.canonical("HTTPS://KAD.ARBITR.RU/Card/"+uuid),kad)
        for invalid in [
            "http://kad.arbitr.ru/Card/"+uuid,
            "https://kad.arbitr.ru.evil.example/Card/"+uuid,
            "https://kad.arbitr.ru@evil.example/Card/"+uuid,
            "https://kad.arbitr.ru:443/Card/"+uuid,
            kad+"#fragment",kad+"?return=anything",
            kad.replacingOccurrences(of:"/Card/",with:"/%43ard/"),
            "https://kad.arbitr.ru/./Card/"+uuid,
            "https://mos-gorsud.ru/user/login",
            "https://ej.synthetic.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123",
            sud+"&case_id=456",sud+"&_uid="+uuid,sud+"&unknown=x",
            sud.replacingOccurrences(of:"case_id=123",with:"case_id=0"),
            "https://127.0.0.1/Card/"+uuid,
            "file:///tmp/card","javascript:alert(1)"
        ] { XCTAssertNil(PublicCaseLink.canonical(invalid),invalid) }
    }

    func testExplicitPasteAndDeduplication() {
        let base="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/"+uuid
        let context="?participant=%D0%A1%D0%B8%D0%BD%D1%82%D0%B5%D1%82%D0%B8%D0%BA%D0%B0&courtAlias=mgs&caseNumber=&back=search"
        XCTAssertNil(PublicCaseLink.canonical(base+context))
        XCTAssertEqual(PublicCaseLink.fromManualPaste(base+context),base)
        XCTAssertEqual(PublicCaseLink.fromManualPaste("http://"+String(base.dropFirst(8))+context),base)
        XCTAssertNil(PublicCaseLink.fromManualPaste(base+context+"&redirect=https://example.org"))
        XCTAssertNil(PublicCaseLink.fromManualPaste(base+context+"&participant=other"))
        XCTAssertNil(PublicCaseLink.fromManualPaste(base+"?participant=value#fragment"))
        XCTAssertNil(PublicCaseLink.fromManualPaste("https://evil.example/details/"+uuid+context))
        var registry=PublicCaseLinkRegistry()
        let imported=registry.importManual(base+context+"\n"+base+"\nhttps://example.org/public\n")
        XCTAssertEqual(imported.added,1)
        XCTAssertEqual(imported.duplicates,1)
        XCTAssertEqual(imported.rejected,1)
        XCTAssertEqual(registry.links,[base])
        let oversized=registry.importManual(String(repeating:"x",count:4*1024*1024+1))
        XCTAssertTrue(oversized.tooLarge)
        XCTAssertEqual(registry.links,[base])
        registry.remove(base)
        XCTAssertTrue(registry.links.isEmpty)
    }
}
