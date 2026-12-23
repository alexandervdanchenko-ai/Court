import Foundation
import XCTest
@testable import CourtPublicMonitor

final class KadManualFixtureTests:XCTestCase {
    private let url="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"
    private let ref=String(repeating:"a",count:64)

    private func selection()throws->KadManualSelection {
        try XCTUnwrap(KadManualSelection(url:url,number:"A99-123/2026",caseRef:ref))
    }
    private func header(id:String="i1",date:String="18.12.2026",next:String="Следующее заседание: 25.12.2026, 9:05, Зал 101")->String {
        """
        <div class="b-chrono-item-header js-chrono-item-header" data-id="\(id)"><div class="l-col"><strong>Первая инстанция</strong>
        <span class="b-reg-date">\(date)</span></div><div class="r-col"><h4 class="b-case-instance">
        <span class="instantion-name"><a href="https://example.invalid">Условный арбитражный суд</a></span></h4>
        <h2 class="b-case-result"><a href="https://example.invalid/test.pdf">Определение</a></h2></div>
        <div class="b-instanceAdditional">\(next)</div></div>
        """
    }
    private func html(num:String="А99-123/2026",headers:String?=nil,extra:String="")->String {
        """
        <html><body>\(extra)<div class="b-case-header g-ec" id="b-case-header"><span class="js-case-header-case_num">\(num)</span>
        <span class="js-case-header-case_num">09АП-123/2026</span></div>
        <div id="chrono_list_content">\(headers ?? header())<div class="b-chrono-item" data-id="event-1"></div></div></body></html>
        """
    }
    private func preview(_ body:String,actual:String?=nil,explicit:Bool=true)throws->KadManualFixtureResult {
        KadManualFixtureAdapter.preview(selection:try selection(),verifiedMainFrameURL:actual ?? url,
                                        html:Data(body.utf8),explicitUserAction:explicit)
    }
    func testHeaderOnlyPartialAndMissingTime() throws {
        let result=try preview(html(headers:header()+header(id:"i2",next:"Следующее заседание: 26.12.2026")))
        XCTAssertEqual(result.status,.partial)
        let facts=try XCTUnwrap(result.preview)
        XCTAssertEqual(facts.number,"А99-123/2026")
        XCTAssertEqual(facts.productions.count,2)
        XCTAssertEqual(facts.visibleChronologyRows,1)
        XCTAssertEqual(facts.productions[0].announcedHearing?.date,"2026-12-25")
        XCTAssertEqual(facts.productions[0].announcedHearing?.localTime,"09:05")
        XCTAssertEqual(facts.productions[0].announcedHearing?.place,"Зал 101")
        XCTAssertNil(facts.productions[1].announcedHearing?.localTime)
        XCTAssertEqual(facts.description,"KadManualPreview(redacted)")
    }
    func testExplicitGestureAndExactPublicCaseIdentity() throws {
        XCTAssertEqual(try preview(html(),explicit:false).status,.manualRequired)
        for actual in [url+"?login=1","https://example.invalid/Card/00000000-0000-0000-0000-000000000001",
                       url.replacingOccurrences(of:"000001",with:"000002")] {
            XCTAssertEqual(try preview(html(),actual:actual).status,.identityMismatch)
        }
        let missing=KadManualFixtureAdapter.preview(selection:try selection(),verifiedMainFrameURL:nil,
                                                    html:Data(html().utf8),explicitUserAction:true)
        XCTAssertEqual(missing.status,.identityMismatch)
        XCTAssertEqual(try preview(html(num:"А99-124/2026")).status,.identityMismatch)
        XCTAssertNil(KadManualSelection(url:url,number:"А99-123/2026",caseRef:ref,uid:"77RS0001-01-2026-000001-01"))
        XCTAssertNil(KadManualSelection(url:"https://my.arbitr.ru/",number:"А99-123/2026",caseRef:ref))
    }
    func testChallengeVisiblePasswordAndHiddenChallenge() throws {
        let visible="<div class='b-pravocaptcha-modal_wrapper'><span>Проверка</span></div>"
        XCTAssertEqual(try preview(html(extra:visible)).status,.manualRequired)
        XCTAssertEqual(try preview(html(extra:"<input type='password'>")).status,.manualRequired)
        XCTAssertNotNil(try preview(html(extra:"<div hidden>"+visible+"</div>")).preview)
        XCTAssertEqual(try preview("<div id='captcha'></div>").status,.manualRequired)
        XCTAssertEqual(try preview("<html><body>503 service unavailable</body></html>").status,.unavailable)
    }
    func testMalformedAndAmbiguousDOMRejectsPreview() throws {
        for body in [html(headers:header()+header()),html(headers:header(next:"Следующее заседание: 31.11.2026")),
                     html(headers:header(next:"Следующее заседание: 25.12.2026, 28:20")),
                     html(headers:header(date:"31.11.2026")),
                     html().replacingOccurrences(of:"chrono_list_content",with:"unknown"),
                     html().replacingOccurrences(of:"09АП-123/2026",with:"А99-999/2026")] {
            XCTAssertNil(try preview(body).preview)
        }
        for bytes in [Data([255,255]),Data(count:MosgorsudPublicParser.maxHTML+1)] {
            XCTAssertNil(KadManualFixtureAdapter.preview(selection:try selection(),verifiedMainFrameURL:url,
                                                         html:bytes,explicitUserAction:true).preview)
        }
    }
    func testAutonomousMonitorNeverRequestsKAD() async {
        let trap:PublicCourtTransport={ _ in XCTFail("Unexpected network"); throw CancellationError() }
        let result=await PublicManualMonitor().check(url:url,enabled:true,transport:trap,now:1_798_000_000)
        XCTAssertEqual(result.status,.unsupported)
        XCTAssertNil(result.lastGood)
    }
}
