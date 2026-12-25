package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class IndependentCaseDetailPresentationTest {
    private val now=1_800_000_000L
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001"
    private val candidate=PersonalReaderCase("33-111/2027","Московский городской суд","Апелляция","2027-01-20 11:30","a".repeat(64),url,
        details=PersonalCaseDetails("hearing","2027-01-20","11:30","PC_ROOM",listOf("PC_PARTY"),emptyList(),false))
    private val obs=PublicCourtObservation(candidate.caseRef!!,url,null,"SYN_STATUS","", "2027-01-15 00:00",now,
        listOf(PublicCourtEvent("2027-01-15","00:00","Предварительное судебное заседание","","Зал 101","preliminary")))
    private val entry=LocalMonitorEntry(candidate.copy(details=null),now,obs,now+1,"PARTIAL")
    private fun rows(c:PersonalReaderCase?=candidate,e:LocalMonitorEntry?=entry)=IndependentCaseDetailPresentation.rows(c,e)
    @Test fun independentHearingIsDatedAndDoesNotMixImportedPcFacts(){
        val r=rows()
        assertEquals("Проверка сайта на телефоне",r.first().label)
        assertEquals("Предварительное заседание",r.single{it.label=="Вид заседания"}.value)
        assertEquals("15.01.2027",r.single{it.label=="Дата"}.value)
        assertEquals("00:00",r.single{it.label=="Время"}.value)
        assertEquals("Зал 101",r.single{it.label=="Зал / кабинет"}.value)
        assertTrue(r.any{it.label=="Последние подтверждённые сведения" && it.value.endsWith("(МСК)")})
        assertTrue(r.any{it.value=="Неполная карточка"})
        assertTrue(r.any{it.value==url});assertTrue(r.any{it.value=="Нет подтверждённых сведений"})
        assertFalse(r.any{it.value.contains("PC_PARTY")||it.value.contains("PC_ROOM")||it.value=="11:30"})
    }
    @Test fun missingAmbiguousAndDateOnlyNeverFabricateDetails(){
        val noHearing=rows(e=entry.copy(observation=obs.copy(nextHearing=null,events=emptyList())))
        assertEquals("Не указано",noHearing.single{it.label=="Дата"}.value)
        assertEquals("Не указано",noHearing.single{it.label=="Время"}.value)
        val ambiguous=rows(e=entry.copy(observation=obs.copy(nextHearing="2027-01-15",events=listOf(
            PublicCourtEvent("2027-01-15",null,"Беседа","","A","conversation"),PublicCourtEvent("2027-01-15",null,"Судебное заседание","","B","hearing")))))
        assertEquals("15.01.2027",ambiguous.single{it.label=="Дата"}.value)
        assertEquals("Не указано",ambiguous.single{it.label=="Время"}.value)
        assertEquals("Не указано",ambiguous.single{it.label=="Вид заседания"}.value)
        assertEquals("Не указано",ambiguous.single{it.label=="Зал / кабинет"}.value)
    }
    @Test fun changedIdentityAndUnverifiedObservationShowNoCourtFactsOrLink(){
        for(r in listOf(rows(c=candidate.copy(number="33-222/2027")),rows(e=entry.copy(identityConflict=true)),
            rows(e=entry.copy(observation=obs.copy(caseRef="b".repeat(64)))),rows(e=entry.copy(observation=null)),rows(e=null))){
            assertFalse(r.any{it.value==url || it.value=="SYN_STATUS" || it.label=="Дата"})
            assertTrue(r.any{it.value=="Нет подтверждённых сведений с телефона."})
        }
    }
}
