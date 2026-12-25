import Foundation
import XCTest
@testable import CourtPublicMonitor

final class PublicManualMonitorTests:XCTestCase {
    private let url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/11111111-2222-3333-4444-555555555555"
    private let now:Int64=1_798_000_000

    private func html(number:String="33-1/2026",uid:String="77RS0001-01-2026-000001-01",
                      stage:String="Предварительное судебное заседание",challenge:String="",table:Bool=true)->String {
        let hearings=table ? """
            <table><thead><tr><th>Дата и время</th><th>Стадия</th><th>Зал</th><th>Результат</th></tr></thead>
            <tbody><tr><td>22.12.2026 13:15</td><td>\(stage)</td><td>101</td><td></td></tr></tbody></table>
            """ : ""
        return """
        <html><body>\(challenge)<ul class="breadcrumb"><li>Московский городской суд</li></ul>
        <div class="card-sud">
          <div class="row"><div class="left">Номер дела</div><div class="right">\(number)</div></div>
          <div class="row"><div class="left">Уникальный идентификатор дела</div><div class="right">\(uid)</div></div>
          <div class="row"><div class="left">Состояние дела</div><div class="right">В производстве</div></div>
          <div class="row"><div class="left">Стороны</div><div class="right">Синтетическая строка без роли</div></div>
        </div>
        <ul><li class="tablist__tab" data-tab="events">Судебные заседания</li>
        <li class="tablist__panel" data-tab="events">\(hearings)</li></ul></body></html>
        """
    }

    private func mock(_ body:String,status:Int=200)->PublicCourtTransport {
        { target in PublicHTTPResponse(status:status,finalURL:target,contentType:"text/html",data:Data(body.utf8)) }
    }

    func testExplicitConsentAndIdentityProposalThenVerified() async throws {
        let first=await PublicManualMonitor().check(url:url,enabled:true,transport:mock(html()),now:now)
        XCTAssertEqual(first.status,.needsConfirmation)
        XCTAssertNil(first.lastGood)
        let proposal=try XCTUnwrap(first.proposal)
        XCTAssertEqual(proposal.identity.number,"33-1/2026")
        XCTAssertEqual(proposal.identity.court,"Московский городской суд")
        XCTAssertEqual(proposal.identity.uid,"77RS0001-01-2026-000001-01")
        XCTAssertEqual(proposal.hearings.first?.eventType,"preliminary")
        XCTAssertEqual(proposal.hearings.first?.date,"2026-12-22")
        XCTAssertEqual(proposal.hearings.first?.time,"13:15")
        XCTAssertEqual(proposal.hearings.first?.room,"101")
        let confirmed=await PublicManualMonitor().check(url:url,enabled:true,expected:proposal.identity,
                                                          transport:mock(html()),now:now+1)
        XCTAssertEqual(confirmed.status,.verified)
        XCTAssertNotNil(confirmed.lastGood)
        let unknown=await PublicManualMonitor().check(url:url,enabled:true,transport:mock(html(stage:"Неизвестная стадия")),now:now)
        XCTAssertEqual(unknown.proposal?.hearings.first?.eventType,"unknown")
    }

    func testChallengePartialWrongIdentityAndHTTPErrorPreservePrevious() async throws {
        let first=await PublicManualMonitor().check(url:url,enabled:true,transport:mock(html()),now:now)
        let proposal=try XCTUnwrap(first.proposal)
        let confirmed=await PublicManualMonitor().check(url:url,enabled:true,expected:proposal.identity,
                                                         transport:mock(html()),now:now+1)
        let old=try XCTUnwrap(confirmed.lastGood)
        for (body,status,expectedStatus) in [
            (html(number:"33-2/2026"),200,PublicCheckStatus.identityMismatch),
            (html(uid:""),200,.identityMismatch),
            (html(challenge:"<div>Я не робот</div>"),200,.manualRequired),
            (html(table:false),200,.partial),
            ("",503,.unavailable)
        ] {
            let result=await PublicManualMonitor().check(url:url,enabled:true,expected:old.identity,
                                                          previous:old,transport:mock(body,status:status),now:now+2)
            XCTAssertEqual(result.status,expectedStatus)
            XCTAssertEqual(result.lastGood,old)
            XCTAssertNil(result.proposal)
        }
    }

    func testNoRequestWithoutOptInNoUnsupportedOriginAndCooldown() async {
        let forbidden:PublicCourtTransport={ _ in XCTFail("unexpected request"); throw CancellationError() }
        let disabled=await PublicManualMonitor().check(url:url,enabled:false,transport:forbidden,now:now)
        XCTAssertEqual(disabled.status,.unsupported)
        let malicious=await PublicManualMonitor().check(url:"https://example.org/public",enabled:true,transport:forbidden,now:now)
        XCTAssertEqual(malicious.status,.unsupported)
        let kad=await PublicManualMonitor().check(url:"https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555",
                                                  enabled:true,transport:forbidden,now:now)
        XCTAssertEqual(kad.status,.unsupported)
        let monitor=PublicManualMonitor()
        let first=await monitor.check(url:url,enabled:true,transport:mock(html()),now:now)
        XCTAssertEqual(first.status,.needsConfirmation)
        let next=await monitor.check(url:url,enabled:true,transport:forbidden,now:now)
        XCTAssertEqual(next.status,.cooldown)
    }

    func testRedirectOnlySameCardWwwAliasAndNoOtherOrigin() async {
        let body=html()
        let wanted=url
        let alias=url.replacingOccurrences(of:"www.",with:"")
        let allowed:PublicCourtTransport={ target in
            if target.absoluteString==wanted {
                return PublicHTTPResponse(status:302,finalURL:target,contentType:nil,data:Data(),location:alias)
            }
            XCTAssertEqual(target.absoluteString,alias)
            return PublicHTTPResponse(status:200,finalURL:target,contentType:"text/html",data:Data(body.utf8))
        }
        let result=await PublicManualMonitor().check(url:url,enabled:true,transport:allowed,now:now)
        XCTAssertEqual(result.status,.needsConfirmation)
        let bad:PublicCourtTransport={ target in
            XCTAssertEqual(target.absoluteString,wanted)
            return PublicHTTPResponse(status:302,finalURL:target,contentType:nil,data:Data(),location:"https://evil.example/card")
        }
        let denied=await PublicManualMonitor().check(url:url,enabled:true,transport:bad,now:now)
        XCTAssertEqual(denied.status,.identityMismatch)
        XCTAssertNil(denied.proposal)
    }

    func testInputCaptchaAndUnsupportedSudrfVsAreFixtureOnly() async {
        let challenged=await PublicManualMonitor().check(url:url,enabled:true,
            transport:mock(html(challenge:"<input name='captcha'>")),now:now)
        XCTAssertEqual(challenged.status,.manualRequired)
        let forbidden:PublicCourtTransport={ _ in XCTFail("unexpected fixture request"); throw CancellationError() }
        for other in ["https://synthetic.mo.sudrf.ru/modules.php?case_id=17&name=sud_delo&name_op=case&srv_num=1",
                      "https://www.vsrf.ru/lk/practice/claims/123"] {
            let result=await PublicManualMonitor().check(url:other,enabled:true,transport:forbidden,now:now)
            XCTAssertEqual(result.status,.unsupported)
        }
    }

    func testCancelledTransportDoesNotCreateObservation() async {
        let transport:PublicCourtTransport={ _ in throw CancellationError() }
        let result=await PublicManualMonitor().check(url:url,enabled:true,transport:transport,now:now)
        XCTAssertEqual(result.status,.cancelled)
        XCTAssertNil(result.proposal)
        XCTAssertNil(result.lastGood)
    }
}
