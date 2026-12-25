package ru.danchenko.courtmonitor.core

import java.net.URI
import java.time.Instant
import kotlinx.serialization.json.Json
import org.junit.Assert.*
import org.junit.Test

/** Anonymized structural fixture reproduces the saved MGS Стороны row.
 * All names/IDs below are synthetic and never real user/court records. */
class MgsPublicPartyTest {
    private val now=Instant.parse("2026-12-20T08:00:00Z").epochSecond
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/10000000-0000-4000-8000-000000000001"
    private val uid="77RS0001-01-2026-000001-01"
    private val c=PersonalReaderCase("33-1/2026","Московский городской суд","Апелляция","2026-12-22 13:15","a".repeat(64),url,uid)
    private fun parties(plaintiffs:List<String>,defendants:List<String>,other:String="")="""
      <div class="row"><div class="left">Стороны</div><div class="right">
      <p class="table-bold-text">Истец</p>${plaintiffs.joinToString("<br/>")}<br/>
      <p class="table-bold-text">Ответчик</p>${defendants.joinToString("<br/>")}<br/>$other</div></div>"""
    private fun html(row:String,number:String=c.number)="""<html><body><ul class="breadcrumb"><li><a href="/mgs">Московский городской суд</a></li></ul>
      <div class="card-sud"><div class="row"><div class="left">Номер дела</div><div class="right">$number</div></div>
      <div class="row"><div class="left">Уникальный идентификатор дела</div><div class="right">$uid</div></div>
      <div class="row"><div class="left">Состояние дела</div><div class="right">В производстве</div></div>$row</div>
      <ul><li class="tablist__tab" data-tab="events">Судебные заседания</li><li class="tablist__panel" data-tab="events"><table>
      <thead><tr><th>Дата и время</th><th>Стадия</th><th>Зал</th><th>Результат</th></tr></thead>
      <tbody><tr><td>22.12.2026 13:15</td><td>Судебное заседание</td><td>101</td><td></td></tr></tbody></table></li></ul></body></html>"""
    private fun transport(row:String,number:String=c.number)=PublicCourtTransport{requested->
        assertEquals(URI(url),requested);PublicCourtResponse(200,requested,"text/html; charset=utf-8",html(row,number).toByteArray())
    }
    private fun initial()=IndependentMonitorRecord.create("00000000-0000-4000-8000-000000000001")
    private fun run(record:IndependentMonitorRecord,at:Long,source:PublicCourtTransport):IndependentMonitorRecord {
        val (claimed,step)=record.claimManual(c,true,at)
        val claim=(step.decision as IndependentMonitorDecision.Check).claim
        val result=PublicCourtMonitor.check(c,claimed.previous(c),source,at)
        return claimed.complete(claim,c,result,at+1)
    }
    @Test fun explicitManualRefreshDisplaysAllConfirmedRolesWithoutPcOrCalendarMixing(){
        val plaintiffs=(1..501).map{"SYN Plaintiff $it"};val defendants=(1..502).map{"SYN Defendant $it"}
        val block=parties(plaintiffs,defendants,"<p class=\"table-bold-text\">Третье лицо</p>SYN Other<br/>")
        val record=run(initial(),now,transport(block));assertFalse(record.schedule.enabled)
        val obs=record.previous(c)!!;assertEquals(plaintiffs,obs.mgsParties!!.plaintiffs);assertEquals(defendants,obs.mgsParties!!.defendants)
        assertEquals(now,obs.mgsParties!!.checkedAt)
        val candidate=c.copy(details=PersonalCaseDetails("unknown",null,null,"",listOf("PC_PRIVATE_TEST"),emptyList(),false))
        val rows=IndependentCaseDetailPresentation.rows(candidate,record.finding(c))
        assertTrue(plaintiffs.all{name->rows.any{it.value==name}});assertTrue(defendants.all{name->rows.any{it.value==name}})
        assertFalse(rows.any{it.value.contains("PC_PRIVATE_TEST")||it.value=="SYN Other"})
        assertTrue(rows.any{it.label=="Стороны на сайте суда — подтверждено"})
        assertTrue(rows.any{it.label=="Время"&&it.value=="13:15"});assertTrue(rows.any{it.value==url})
        val calendar=IndependentCalendarProjection.confirmedHearing(c,obs)!!.case.details!!
        assertTrue(calendar.plaintiffs.isEmpty());assertTrue(calendar.defendants.isEmpty())
    }
    @Test fun missingOrAmbiguousPartyBlockRetainsLastKnownWithDistinctTimestamp(){
        val block=parties(listOf("SYN Plaintiff"),listOf("SYN Defendant"))
        val good=run(initial(),now,transport(block));val original=good.previous(c)!!.mgsParties
        val missing=run(good,now+4,transport(""));val updated=missing.previous(c)!!
        assertEquals(now+4,updated.checkedAt);assertEquals(original,updated.mgsParties)
        val stale=IndependentCaseDetailPresentation.rows(c,missing.finding(c))
        assertTrue(stale.any{it.value=="SYN Plaintiff"});assertTrue(stale.any{it.label=="Стороны"&&it.value.contains("не подтвердила")})
        val duplicate=run(missing,now+8,transport(block+block));assertEquals(original,duplicate.previous(c)!!.mgsParties)
        val changed=run(duplicate,now+12,transport(parties(listOf("SYN New"),listOf("SYN Defendant"))))
        assertEquals(listOf("SYN New"),changed.previous(c)!!.mgsParties!!.plaintiffs)
        assertEquals(now+12,changed.previous(c)!!.mgsParties!!.checkedAt)
        assertTrue(changed.finding(c)!!.lastChanged)
    }
    @Test fun malformedRoleMarkupWrongIdentityAndHiddenNeverConfirmNames(){
        val valid=parties(listOf("SYN Plaintiff"),listOf("SYN Defendant"))
        val invalid=listOf(valid.replace("<p class=\"table-bold-text\">Истец</p>","<span>Истец</span>"),
            valid.replace("class=\"row\"","class=\"row\" hidden"),
            valid.replace("Ответчик","Представитель"),valid.replace("SYN Plaintiff","<a href=\"#\">SYN Plaintiff</a>"),
            valid.replace("SYN Plaintiff","SYN\u202e Plaintiff"))
        for(block in invalid){
            val result=PublicCourtMonitor.check(c,null,transport(block),now)
            assertNotNull(result.observation);assertNull(result.observation!!.mgsParties)
        }
        val wrong=PublicCourtMonitor.check(c,null,transport(valid,"33-2/2026"),now)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,wrong.status);assertNull(wrong.observation)
    }
    @Test fun legacyObservationWithoutRolesReadsAndCurrentWireDoesNotInventThem(){
        val old=PublicCourtMonitor.check(c,null,transport(""),now).observation!!
        val json=Json{ignoreUnknownKeys=false;isLenient=false}
        val encoded=json.encodeToString(PublicCourtObservation.serializer(),old)
        assertFalse(encoded.contains("mgsParties"));assertEquals(old,json.decodeFromString(PublicCourtObservation.serializer(),encoded))
        val fresh=PublicCourtMonitor.check(c,null,transport(parties(listOf("SYN P"),listOf("SYN D"))),now).observation!!
        assertEquals(fresh,json.decodeFromString(PublicCourtObservation.serializer(),json.encodeToString(PublicCourtObservation.serializer(),fresh)))
        assertFalse(fresh.toString().contains("SYN P"));assertFalse(fresh.mgsParties.toString().contains("SYN P"))
    }
}
