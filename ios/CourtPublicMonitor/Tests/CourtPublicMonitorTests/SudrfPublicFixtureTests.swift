import Foundation
import XCTest
@testable import CourtPublicMonitor

final class SudrfPublicFixtureTests:XCTestCase {
    private let url="https://synthetic.mo.sudrf.ru/modules.php?case_id=17&delo_id=1540005&name=sud_delo&name_op=case&new=0&srv_num=1"
    private let uid="50RS0021-01-2026-000001-01"
    private let now:Int64=1_798_000_000

    private func movement(date:String="22.12.2026",time:String="13:15",label:String="Судебное заседание")->String {
        """
        <table><tr><th colspan="8">Движение дела</th></tr>
        <tr><th>Наименование события</th><th>Дата события</th><th>Время</th><th>Место проведения</th>
        <th>Результат события</th><th>Основание</th><th>Примечание</th><th>Дата размещения</th></tr>
        <tr><td>\(label)</td><td>\(date)</td><td>\(time)</td><td>зал 101</td><td></td><td></td><td></td><td>01.12.2026</td></tr></table>
        """
    }
    private func info(_ uid:String)->String {
        """
        <table><tr><td>Уникальный идентификатор дела</td><td>\(uid)</td></tr>
        <tr><td>Состояние дела</td><td>В производстве</td></tr>
        <tr><td>Стороны</td><td>Синтетическая строка</td></tr></table>
        """
    }
    private func classic(number:String="2-17/2026",u:String?=nil,body:String?=nil,extra:String="")->String {
        """
        <html><head><meta charset="windows-1251"><title>Условный городской суд</title></head>
        <body>\(extra)<div class="heading_title">Условный городской суд</div><div id="content">
        <div class="title">Гражданские дела — первая инстанция</div><div class="casenumber">ДЕЛО № \(number)</div>
        <ul><li id="tab1">ДЕЛО</li><li id="tab2">ДВИЖЕНИЕ ДЕЛА</li></ul>
        <div id="cont1">\(info(u ?? uid))</div><div id="cont2">\(body ?? movement())</div></div></body></html>
        """
    }
    private func modern()->String {
        let body=movement(time:"",label:"Беседа")
        return """
        <html><head><meta charset="utf-8"><title>Условный городской суд</title></head>
        <body><div class="heading_title">Условный городской суд</div><div class="name-instanse">Гражданские дела — первая инстанция</div>
        <div id="case_window"><div class="case-num">ДЕЛО № 2-17/2026</div>
        <ul><li id="tab_id_Case">ДЕЛО</li><li id="tab_id_EventList">ДВИЖЕНИЕ ДЕЛА</li></ul>
        <div id="tab_content_Case">\(info(uid))</div>
        <div id="tab_content_EventList">\(body)<div class="mobile-lawcase">\(body)</div></div></div></body></html>
        """
    }
    private func response(_ html:String,encoding:String.Encoding = .windowsCP1251,
                          charset:String="windows-1251",status:Int=200,final:String?=nil)throws->PublicHTTPResponse {
        PublicHTTPResponse(status:status,finalURL:try XCTUnwrap(URL(string:final ?? url)),contentType:"text/html; charset="+charset,
                           data:try XCTUnwrap(html.data(using:encoding)))
    }
    func testClassicCP1251ModernUTF8AndExplicitIdentity() throws {
        let first=SudrfPublicFixtureAdapter.evaluate(url:url,response:try response(classic()),now:now)
        XCTAssertEqual(first.status,.needsConfirmation)
        let proposal=try XCTUnwrap(first.proposal)
        XCTAssertNil(first.lastGood)
        XCTAssertEqual(proposal.identity.number,"2-17/2026")
        XCTAssertEqual(proposal.identity.court,"Условный городской суд")
        XCTAssertEqual(proposal.identity.instance,"Первая инстанция")
        XCTAssertEqual(proposal.identity.uid,uid)
        XCTAssertEqual(proposal.identity.courtZone,"Europe/Moscow")
        XCTAssertEqual(proposal.events.first?.eventType,"hearing")
        XCTAssertEqual(proposal.events.first?.time,"13:15")
        XCTAssertEqual(proposal.events.first?.room,"зал 101")
        let verified=SudrfPublicFixtureAdapter.evaluate(url:url,response:try response(classic()),expected:proposal.identity,now:now+1)
        XCTAssertEqual(verified.status,.verified)
        let modernResult=SudrfPublicFixtureAdapter.evaluate(url:url,response:try response(modern(),encoding:.utf8,charset:"utf-8"),now:now)
        XCTAssertEqual(modernResult.status,.needsConfirmation)
        XCTAssertEqual(modernResult.proposal?.events.count,1)
        XCTAssertNil(modernResult.proposal?.events.first?.time)
        XCTAssertEqual(modernResult.proposal?.events.first?.eventType,"conversation")
    }
    func testWrongIdentityCaptchaPartialAndRedirectKeepLastGood() throws {
        let first=SudrfPublicFixtureAdapter.evaluate(url:url,response:try response(classic()),now:now)
        let identity=try XCTUnwrap(first.proposal?.identity)
        let accepted=SudrfPublicFixtureAdapter.evaluate(url:url,response:try response(classic()),expected:identity,now:now+1)
        let old=try XCTUnwrap(accepted.lastGood)
        let candidates:[(PublicHTTPResponse,PublicCheckStatus)]=[
            (try response(classic(number:"2-18/2026")),.identityMismatch),
            (try response(classic(u:"50RS0022-01-2026-000001-01")),.identityMismatch),
            (try response(classic(extra:"<input name='captcha'>")),.manualRequired),
            (try response(classic(body:"")),.partial),
            (try response(classic(body:movement(date:"31.02.2026"))),.partial),
            (try response(classic(),final:url.replacingOccurrences(of:"case_id=17",with:"case_id=18")),.identityMismatch),
            (try response("",status:429),.manualRequired),
            (try response(classic(),encoding:.utf8,charset:"utf-8"),.partial)
        ]
        for (body,wanted) in candidates {
            let actual=SudrfPublicFixtureAdapter.evaluate(url:url,response:body,expected:identity,previous:old,now:now+2)
            XCTAssertEqual(actual.status,wanted)
            XCTAssertEqual(actual.lastGood,old)
            XCTAssertNil(actual.proposal)
        }
    }
    func testKnownZoneAndExactPublicURLsOnly() throws {
        let data=try response(classic())
        XCTAssertEqual(SudrfPublicFixtureAdapter.evaluate(url:url.replacingOccurrences(of:".mo.",with:".unknown."),response:data,now:now).status,.unsupported)
        for invalid in [url+"&case_id=18",url+"&captchaid=secret",url.replacingOccurrences(of:"synthetic.mo.sudrf.ru",with:"ej.sudrf.ru"),
                        "https://kad.arbitr.ru/Card/11111111-2222-3333-4444-555555555555"] {
            XCTAssertNil(SudrfPublicFixtureAdapter.canonical(invalid))
            XCTAssertEqual(SudrfPublicFixtureAdapter.evaluate(url:invalid,response:data,now:now).status,.unsupported)
        }
        XCTAssertEqual(SudrfPublicFixtureAdapter.verifiedZone(url),"Europe/Moscow")
        XCTAssertEqual(SudrfPublicFixtureAdapter.verifiedZone(url.replacingOccurrences(of:"synthetic.mo.sudrf.ru",with:"2kas.sudrf.ru")),"Europe/Moscow")
    }
}
