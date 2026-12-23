package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class KadManualAdapterTest {
    private val url="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"
    private val c=PersonalReaderCase("A99-123/2026","Условный арбитражный суд","Арбитраж","",
        caseRef="a".repeat(64),publicUrl=url)
    private fun header(id:String="i1",date:String="18.12.2026",next:String="Следующее заседание: 25.12.2026, 9:05, Зал 101")=
        """<div class="b-chrono-item-header js-chrono-item-header" data-id="$id"><div class="l-col"><strong>Первая инстанция</strong>
        <span class="b-reg-date">$date</span></div><div class="r-col"><h4 class="b-case-instance">
        <span class="instantion-name"><a href="https://example.invalid">Условный арбитражный суд</a></span></h4>
        <h2 class="b-case-result"><a href="https://example.invalid/test.pdf">Определение</a></h2></div>
        <div class="b-instanceAdditional">$next</div></div>"""
    private fun html(num:String="А99-123/2026",headers:String=header(),extra:String="")=
        """<html><body>$extra<div class="b-case-header g-ec" id="b-case-header"><span class="js-case-header-case_num">$num</span>
        <span class="js-case-header-case_num">09АП-123/2026</span></div>
        <div id="chrono_list_content">$headers<div class="b-chrono-item" data-id="event-1"></div></div></body></html>"""
    private fun preview(s:String=html(),case:PersonalReaderCase=c,actual:String?=url,explicit:Boolean=true)=
        KadManualAdapter.preview(case,actual,s.toByteArray(),explicit)
    @Test fun headerPreviewIsExplicitPartialNotAutonomousVerification() {
        assertEquals(url,KadManualAdapter.manualLink(c))
        assertFalse(PublicCourtMonitor.support(c))
        val r=preview(html(headers=header()+header("i2",next="Следующее заседание: 26.12.2026")))
        assertEquals(PublicCourtStatus.PARTIAL,r.status)
        val p=r.preview!!
        assertEquals("А99-123/2026",p.number);assertEquals(2,p.productions.size);assertEquals(1,p.visibleChronologyRows)
        assertEquals("2026-12-25",p.productions[0].announcedHearing!!.date)
        assertEquals("09:05",p.productions[0].announcedHearing!!.localTime)
        assertNull(p.productions[1].announcedHearing!!.localTime)
        assertFalse(p.toString().contains(c.number))
    }
    @Test fun explicitHumanAndMainFrameIdentityRequired() {
        assertEquals(PublicCourtStatus.MANUAL_REQUIRED,preview(explicit=false).status)
        for(other in listOf(null,url+"?login=1","https://example.invalid/Card/00000000-0000-0000-0000-000000000001",
            "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000002")) {
            assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,preview(actual=other).status)
        }
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,preview(html(num="А99-124/2026")).status)
        assertNull(KadManualAdapter.manualLink(c.copy(uid="77RS0001-01-2026-000001-01")))
        assertNull(KadManualAdapter.manualLink(c.copy(publicUrl="https://my.arbitr.ru/")))
    }
    @Test fun visibleChallengeOverridesStaleCardAndHiddenEmptyDoesNot() {
        val visible="""<div class="b-pravocaptcha-modal_wrapper"><span>Проверка</span></div>"""
        assertEquals(PublicCourtStatus.MANUAL_REQUIRED,preview(html(extra=visible)).status)
        val hidden="""<div hidden><div class="b-pravocaptcha-modal_wrapper"><span>Проверка</span></div></div>"""
        assertNotNull(preview(html(extra=hidden)).preview)
        assertEquals(PublicCourtStatus.MANUAL_REQUIRED,preview("<div id='captcha'></div>").status)
        assertEquals(PublicCourtStatus.UNAVAILABLE,preview("<html><body>503 service unavailable</body></html>").status)
    }
    @Test fun malformedOrAmbiguousHeaderNeverReturnsUsablePreview() {
        for(body in listOf(html(headers=header()+header()),html(headers=header(next="Следующее заседание: 31.11.2026")),
            html(headers=header(next="Следующее заседание: 25.12.2026, 28:20")),
            html(headers=header(date="31.11.2026")),html().replace("chrono_list_content","unknown"),
            html().replace("09АП-123/2026","А99-999/2026"))) {
            assertNull(preview(body).preview)
        }
        assertNull(KadManualAdapter.preview(c,url,ByteArray(PublicCourtMonitor.MAX_HTML+1),true).preview)
        assertNull(KadManualAdapter.preview(c,url,byteArrayOf(-1,-1),true).preview)
    }
    @Test fun noTransportOrWriteEvenWhenExplicitAutonomousCheckCalled(){
        val old=PublicCourtObservation(c.caseRef!!,url,null,"Known good","",null,1,emptyList())
        var called=false
        val trap=PublicCourtTransport{called=true;error("network")}
        val r=PublicCourtMonitor.check(c,old,trap,2)
        assertEquals(PublicCourtStatus.MANUAL_REQUIRED,r.status)
        assertEquals(old,r.observation);assertFalse(called)
        val wrong=old.copy(publicUrl=url.replace("000001","000002"))
        assertNull(PublicCourtMonitor.check(c,wrong,trap,2).observation)
        assertFalse(called)
    }
}
