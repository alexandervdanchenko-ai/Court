package ru.danchenko.courtmonitor.core

import java.net.URI
import java.time.Instant
import org.junit.Assert.*
import org.junit.Test

class PublicCourtMonitorTest {
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/10000000-0000-4000-8000-000000000001"
    private val uid="77RS0001-01-2026-000001-01"
    private val now=Instant.parse("2026-12-20T08:00:00Z").epochSecond
    private val c=PersonalReaderCase("33-1/2026","Московский городской суд","Апелляция","2026-12-22 13:15",
        caseRef="a".repeat(64),publicUrl=url,uid=uid)
    private fun html(number:String="33-1/2026",u:String=uid,hearing:String="22.12.2026 13:15",
                     outcome:String="",table:Boolean=true,challenge:String="") = """
      <html><body>$challenge<ul class="breadcrumb"><li><a href="/mgs">Московский городской суд</a></li></ul>
      <div class="card-sud">
       <div class="row"><div class="left">Номер дела</div><div class="right">$number</div></div>
       <div class="row"><div class="left">Уникальный идентификатор дела</div><div class="right">$u</div></div>
       <div class="row"><div class="left">Состояние дела</div><div class="right">В производстве</div></div>
      </div>
      <ul><li class="tablist__tab" data-tab="events">Судебные заседания</li>
       <li class="tablist__panel" data-tab="events">${if(table)"""<table><thead><tr><th>Дата и время</th><th>Стадия</th><th>Зал</th><th>Результат</th></tr></thead>
       <tbody><tr><td>$hearing</td><td>Судебное заседание</td><td>101</td><td>$outcome</td></tr></tbody></table>""" else ""}</li></ul></body></html>
    """.trimIndent()
    private fun transport(body:String,status:Int=200,final:URI=URI(url),location:String?=null)=
        PublicCourtTransport { PublicCourtResponse(status,final,"text/html; charset=utf-8",body.toByteArray(),location) }
    @Test fun exactVerifiedAndUnchanged() {
        val first=PublicCourtMonitor.check(c,transport=transport(html()),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,first.status)
        assertFalse(first.changed)
        val obs=first.observation!!
        assertEquals("2026-12-22 13:15",obs.nextHearing)
        assertEquals(uid,obs.uid)
        assertEquals("зал 101",obs.events.single().place)
        val again=PublicCourtMonitor.check(c,obs,transport(html()),now+10)
        assertEquals(PublicCourtStatus.UNCHANGED,again.status)
        assertEquals(now+10,again.observation!!.checkedAt)
    }
    @Test fun rejectWrongNumberUidAndPreserveLastGood() {
        val obs=PublicCourtMonitor.check(c,transport=transport(html()),now=now).observation!!
        for(body in listOf(html(number="33-2/2026"),html(u="77RS0002-01-2026-000001-01"),html(u=""))) {
            val r=PublicCourtMonitor.check(c,obs,transport(body),now+1)
            assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,r.status)
            assertEquals(obs,r.observation);assertFalse(r.changed)
        }
    }
    @Test fun partialCaptchaAndUnavailableKeepPrevious() {
        val obs=PublicCourtMonitor.check(c,transport=transport(html()),now=now).observation!!
        val partial=PublicCourtMonitor.check(c,obs,transport(html(table=false)),now+1)
        assertEquals(PublicCourtStatus.PARTIAL,partial.status)
        val challenge=PublicCourtMonitor.check(c,obs,transport(html(challenge="<div>Я не робот</div>")),now+1)
        assertEquals(PublicCourtStatus.MANUAL_REQUIRED,challenge.status)
        val offline=PublicCourtMonitor.check(c,obs,transport("",503),now+1)
        assertEquals(PublicCourtStatus.UNAVAILABLE,offline.status)
        for(r in listOf(partial,challenge,offline)){assertEquals(obs,r.observation);assertFalse(r.changed)}
    }
    @Test fun firstPartialCannotEraseImportedHearing() {
        val r=PublicCourtMonitor.check(c,transport=transport(html(hearing="23.12.2026 14:15")),now=now)
        assertEquals(PublicCourtStatus.PARTIAL,r.status);assertNull(r.observation)
    }
    @Test fun cancellationEvidenceAndDateOnlyKnown() {
        val obs=PublicCourtMonitor.check(c,transport=transport(html()),now=now).observation!!
        val r=PublicCourtMonitor.check(c,obs,transport(html(outcome="Снято с рассмотрения")),now+1)
        assertEquals(PublicCourtStatus.VERIFIED,r.status);assertTrue(r.changed);assertNull(r.observation!!.nextHearing)
        val d=PublicCourtMonitor.check(c.copy(nextHearing=""),transport=transport(html(hearing="20.12.2026")),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,d.status)
        assertEquals("2026-12-20",d.observation!!.nextHearing)
        assertNull(d.observation!!.events.single().time)
    }
    @Test fun noArbitraryOriginOrRedirect() {
        var calls=0
        val t=PublicCourtTransport{calls++;PublicCourtResponse(200,it,"text/html",html().toByteArray())}
        for(raw in listOf("https://evil.example/x",url+"?participant=private",url+"#x","http://"+url.substringAfter("https://"),
            "https://ej.sudrf.ru/history/appeals","https://kad.arbitr.ru/Card/10000000-0000-4000-8000-000000000001")) {
            assertEquals(PublicCourtStatus.UNSUPPORTED,PublicCourtMonitor.check(c.copy(publicUrl=raw),transport=t,now=now).status)
        }
        assertEquals(0,calls)
        val result=PublicCourtMonitor.check(c,transport=transport("",302,location="https://evil.example/exfil"),now=now)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,result.status)
        assertNull(result.observation)
        val alias=URI(url.replace("www.",""))
        val allowed=PublicCourtTransport{target-> if(target==URI(url)) PublicCourtResponse(302,target,"text/html",byteArrayOf(),alias.toString())
           else PublicCourtResponse(200,target,"text/html",html().toByteArray())}
        assertEquals(PublicCourtStatus.VERIFIED,PublicCourtMonitor.check(c,transport=allowed,now=now).status)
    }
    @Test fun oversizedAndConflictingCourtNeverModify() {
        val bad=PublicCourtTransport{PublicCourtResponse(200,it,"text/html",ByteArray(PublicCourtMonitor.MAX_HTML+1))}
        assertEquals(PublicCourtStatus.PARTIAL,PublicCourtMonitor.check(c,transport=bad,now=now).status)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,PublicCourtMonitor.check(c,
            transport=transport(html().replace("Московский городской суд","Другой районный суд")),now=now).status)
    }
    @Test fun unicodeCourtWordBoundarySkipsJudgeBreadcrumb() {
        val body=html().replace("<ul class=\"breadcrumb\">","<ul class=\"breadcrumb\"><li>Судья</li>")
        val r=PublicCourtMonitor.check(c,transport=transport(body),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,r.status)
        // A look-alike word must not establish the court identity.
        val fake=html().replace("Московский городской суд","Московский городской судья")
        assertEquals(PublicCourtStatus.PARTIAL,PublicCourtMonitor.check(c,transport=transport(fake),now=now).status)
    }
    @Test fun missingSelectedUidDoesNotImplicitlyBindPublicCardUid() {
        val unbound=c.copy(uid=null)
        val first=PublicCourtMonitor.check(unbound,transport=transport(html()),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,first.status)
        assertNull(first.observation!!.uid)
        val repeat=PublicCourtMonitor.check(unbound,first.observation,transport(html()),now+10)
        assertEquals(PublicCourtStatus.UNCHANGED,repeat.status)
        assertNull(repeat.observation!!.uid)
        // When PC explicitly selected a UID, mismatching cards still fail.
        val known=PublicCourtMonitor.check(c,transport=transport(html()),now=now).observation!!
        val wrong=PublicCourtMonitor.check(c,known,transport(html(u="77RS0002-01-2026-000001-01")),now+1)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,wrong.status)
        assertEquals(known,wrong.observation)
    }
}
