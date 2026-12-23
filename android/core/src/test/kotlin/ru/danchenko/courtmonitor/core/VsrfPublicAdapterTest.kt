package ru.danchenko.courtmonitor.core

import java.net.URI
import java.time.Instant
import org.junit.Assert.*
import org.junit.Test

class VsrfPublicAdapterTest {
    private val url="https://www.vsrf.ru/lk/practice/claims/123456"
    private val now=Instant.parse("2026-12-20T08:00:00Z").epochSecond
    private val c=PersonalReaderCase("5-КФ26-9999-К2","Верховный Суд Российской Федерации","Верховный Суд РФ","",
        caseRef="f".repeat(64),publicUrl=url)
    private fun block(num:String=c.number,event:String="Отказано в передаче жалобы",date:String="19.12.2026")=
        """<section><div>$num</div><div>Жалоба</div><span>15.12.2026</span>
        <h3>Ключевые сведения</h3><span>Дата поступления:</span><span>15.12.2026</span>
        <span>Суд 1-й инстанции:</span><span>Условный суд</span>
        <h3>Участники</h3><span>Заявитель:</span><span>Тестовое лицо</span>
        <h3>Ход рассмотрения</h3><span>1</span><span>$date</span><span>$event</span>
        <span>Показать подробную информацию</span></section>"""
    private fun html(body:String=block())="<html><body><h1>Карточка производства</h1>$body<footer>ВЕРХОВНЫЙ СУД РОССИЙСКОЙ ФЕДЕРАЦИИ</footer></body></html>"
    private fun transport(body:String=html(),code:Int=200,final:URI=URI(url))=PublicCourtTransport{requested->
        assertEquals(URI(url),requested)
        PublicCourtResponse(code,final,"text/html; charset=utf-8",body.toByteArray())
    }
    @Test fun exactPublicProductionAndUnchangedRepeat(){
        assertTrue(PublicCourtMonitor.support(c))
        val r=PublicCourtMonitor.check(c,transport=transport(),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,r.status)
        assertEquals("Отказано в передаче жалобы",r.observation!!.result)
        assertEquals(c.publicUrl,r.observation!!.publicUrl)
        assertNull(r.observation!!.uid)
        assertNull(r.observation!!.nextHearing)
        assertTrue(r.observation!!.events.all{it.time==null})
        val repeat=PublicCourtMonitor.check(c,r.observation,transport(),now+5)
        assertEquals(PublicCourtStatus.UNCHANGED,repeat.status)
    }
    @Test fun ambiguousNumberAndRepeatedProductionNeverReplace(){
        val old=PublicCourtMonitor.check(c,transport=transport(),now=now).observation!!
        for((body,status) in listOf(
            html(block("5-КФ26-9998-К2")) to PublicCourtStatus.IDENTITY_MISMATCH,
            html(block()+block()) to PublicCourtStatus.PARTIAL,
            html(block().replace("<h3>Ход рассмотрения</h3>","")) to PublicCourtStatus.PARTIAL,
            html(block().replace("Показать подробную информацию","")) to PublicCourtStatus.PARTIAL,
            html(block(event="Приобщение документа")) to PublicCourtStatus.PARTIAL)) {
            val r=PublicCourtMonitor.check(c,old,transport(body),now+1)
            assertEquals(status,r.status);assertEquals(old,r.observation)
        }
    }
    @Test fun captchaErrorsRedirectAndNoCredentials(){
        val old=PublicCourtMonitor.check(c,transport=transport(),now=now).observation!!
        for((transport,status) in listOf(
            transport("<html><body>Я не робот</body></html>") to PublicCourtStatus.MANUAL_REQUIRED,
            transport(code=429) to PublicCourtStatus.MANUAL_REQUIRED,
            transport(code=503) to PublicCourtStatus.UNAVAILABLE,
            transport(code=302) to PublicCourtStatus.IDENTITY_MISMATCH,
            transport(final=URI("https://www.vsrf.ru/lk/practice/claims/123457")) to PublicCourtStatus.IDENTITY_MISMATCH)) {
            val r=PublicCourtMonitor.check(c,old,transport,now+1)
            assertEquals(status,r.status);assertEquals(old,r.observation)
        }
    }
    @Test fun unsupportedPrivateSearchUidAndOtherCourtWithoutNetwork(){
        var called=false
        val trap=PublicCourtTransport{called=true;error("network")}
        for(other in listOf(c.copy(publicUrl=url+"?fio=Test"),c.copy(publicUrl="https://www.vsrf.ru/lk/practice/claims"),
            c.copy(uid="77RS0001-01-2026-000001-01"),c.copy(courtName="Другой суд"),
            c.copy(publicUrl="https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000001"))) {
            assertEquals(PublicCourtStatus.UNSUPPORTED,PublicCourtMonitor.check(other,transport=trap,now=now).status)
        }
        assertFalse(called)
    }
    @Test fun noGuessingHearingOrDatesAndStrictUtf8(){
        for(x in listOf(transport(html(block(event="Назначено судебное заседание"))),
            transport(html(block(date="31.11.2026"))),
            transport(html(block(date="21.12.2026"))),
            PublicCourtTransport{PublicCourtResponse(200,URI(url),"text/html",byteArrayOf(-1,-1))})) {
            assertEquals(PublicCourtStatus.PARTIAL,PublicCourtMonitor.check(c,transport=x,now=now).status)
        }
        assertEquals(PublicCourtStatus.PARTIAL,PublicCourtMonitor.check(c.copy(nextHearing="2026-12-25 12:00"),transport=transport(),now=now).status)
    }
}
