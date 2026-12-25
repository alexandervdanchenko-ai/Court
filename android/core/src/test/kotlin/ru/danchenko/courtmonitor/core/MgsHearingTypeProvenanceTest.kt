package ru.danchenko.courtmonitor.core

import java.net.URI
import java.time.Instant
import kotlinx.serialization.json.Json
import org.junit.Assert.*
import org.junit.Test

/** Anonymized saved MGS structure with both Stage and access-type columns. */
class MgsHearingTypeProvenanceTest {
    private val now=Instant.parse("2026-12-20T08:00:00Z").epochSecond
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/10000000-0000-4000-8000-000000000001"
    private val uid="77RS0001-01-2026-000001-01"
    private val c=PersonalReaderCase("33-1/2026","Московский городской суд","Апелляция","","a".repeat(64),url,uid)
    private fun html(stage:String,date:String="22.12.2026 13:15",access:String="открытое",extra:String="",stageColumn:Boolean=true)="""
      <html><body><ul class="breadcrumb"><li><a href="/mgs">Московский городской суд</a></li></ul>
      <div class="card-sud"><div class="row"><div class="left">Номер дела</div><div class="right">33-1/2026</div></div>
      <div class="row"><div class="left">Уникальный идентификатор дела</div><div class="right">$uid</div></div>
      <div class="row"><div class="left">Состояние дела</div><div class="right">В производстве</div></div></div>
      <ul><li class="tablist__tab" data-tab="events">Судебные заседания</li><li class="tablist__panel" data-tab="events"><table>
      <thead><tr><th>Дата и время</th><th>Зал</th>${if(stageColumn)"<th>Стадия</th>" else ""}<th>Результат</th><th>Тип судебного заседания/слушания</th></tr></thead>
      <tbody><tr><td>$date</td><td>101</td>${if(stageColumn)"<td>$stage</td>" else ""}<td></td><td>$access</td></tr>$extra</tbody></table></li></ul></body></html>"""
    private fun transport(body:String)=PublicCourtTransport{requested->
        assertEquals(URI(url),requested);PublicCourtResponse(200,requested,"text/html; charset=utf-8",body.toByteArray())
    }
    private fun check(stage:String,date:String="22.12.2026 13:15",access:String="открытое",extra:String="",stageColumn:Boolean=true,
                      old:PublicCourtObservation?=null,at:Long=now):PublicCourtResult=
        PublicCourtMonitor.check(c,old,transport(html(stage,date,access,extra,stageColumn)),at)
    private fun projected(obs:PublicCourtObservation)=IndependentCalendarProjection.confirmedHearing(c,obs)!!.case
    @Test fun missingStageOrAccessColumnNeverInventsHearingKindButPreservesRoomAndClock(){
        for(column in listOf(true,false)){
            val result=check("",stageColumn=column);assertEquals(PublicCourtStatus.VERIFIED,result.status)
            val obs=result.observation!!;assertEquals("unknown",obs.events.single().hearingType)
            assertFalse(obs.events.single().name=="Судебное заседание")
            val case=projected(obs);val d=case.details!!
            assertEquals("unknown",d.hearingType);assertEquals("2026-12-22",d.hearingDate)
            assertEquals("13:15",d.hearingTime);assertEquals("зал 101",d.room)
            val export=NativeCalendarHandoff.publicHearing(case)!!
            assertFalse(export.allDay);assertTrue(export.title.contains("вид не указан"));assertFalse(export.title.contains("Судебное заседание"))
        }
        val dateOnly=projected(check("",date="22.12.2026").observation!!)
        assertNull(dateOnly.details!!.hearingTime);assertEquals("зал 101",dateOnly.details!!.room)
        assertTrue(NativeCalendarHandoff.publicHearing(dateOnly)!!.allDay)
    }
    @Test fun exactStagesOnlyAndAccessNeverReclassifies(){
        val cases=mapOf("Судебное заседание" to "hearing","Предварительное судебное заседание" to "preliminary",
            "Беседа" to "conversation","Собеседование" to "interview","Подготовка дела" to "preparation",
            "Предварительное заседание (перенос)" to "unknown","открытое" to "unknown")
        for((stage,kind) in cases){
            val obs=check(stage,access="открытое").observation!!
            assertEquals(kind,obs.events.single().hearingType);assertEquals(kind,projected(obs).details!!.hearingType)
        }
        // Even a misleading access field cannot stand in for the Stage column.
        assertEquals("unknown",projected(check("",access="Предварительное судебное заседание").observation!!).details!!.hearingType)
    }
    @Test fun legacyGenericCacheUnknownAndFreshExplicitStageCanCorrectItWithoutLosingHearing(){
        val legacy=check("Судебное заседание").observation!!.let{it.copy(events=it.events.map{event->event.copy(hearingType=null)})}
        val wire=Json.encodeToString(PublicCourtObservation.serializer(),legacy)
        assertFalse(wire.contains("hearingType"));assertEquals(legacy,Json.decodeFromString(PublicCourtObservation.serializer(),wire))
        val before=projected(legacy).details!!;assertEquals("unknown",before.hearingType);assertEquals("зал 101",before.room)
        val fresh=check("Предварительное судебное заседание",old=legacy,at=now+4)
        assertEquals(PublicCourtStatus.VERIFIED,fresh.status);assertTrue(fresh.changed)
        assertEquals("preliminary",projected(fresh.observation!!).details!!.hearingType)
        val notDeclared=check("",old=fresh.observation,at=now+8)
        assertEquals(PublicCourtStatus.VERIFIED,notDeclared.status);assertTrue(notDeclared.changed)
        val after=projected(notDeclared.observation!!).details!!;assertEquals("unknown",after.hearingType)
        assertEquals(before.hearingDate,after.hearingDate);assertEquals(before.hearingTime,after.hearingTime);assertEquals(before.room,after.room)
    }
    @Test fun ambiguousSameTimeRowsCannotChooseTypeOrRoom(){
        val extra="<tr><td>22.12.2026 13:15</td><td>102</td><td>Беседа</td><td></td><td>открытое</td></tr>"
        val obs=check("",extra=extra).observation!!
        val result=projected(obs).details!!;assertEquals("unknown",result.hearingType);assertEquals("",result.room)
        assertEquals("13:15",result.hearingTime)
    }
    @Test fun manualRefreshCacheCardAndCalendarUseSameUnknownTypeEvidence(){
        val r=IndependentMonitorRecord.create("00000000-0000-4000-8000-000000000001")
        val (claimed,step)=r.claimManual(c,true,now);val claim=(step.decision as IndependentMonitorDecision.Check).claim
        val result=PublicCourtMonitor.check(c,null,transport(html("")),now)
        val saved=claimed.complete(claim,c,result,now+1)
        val rows=IndependentCaseDetailPresentation.rows(c,saved.finding(c))
        assertTrue(rows.any{it.label=="Вид заседания"&&it.value=="Не указано"})
        assertTrue(rows.any{it.label=="Зал / кабинет"&&it.value=="зал 101"})
        val export=NativeCalendarHandoff.publicHearing(projected(saved.previous(c)!!))!!
        assertTrue(export.title.contains("вид не указан"));assertFalse(saved.schedule.enabled)
    }
}
