package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class PersonalCaseDetailsTest {
    private val url="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/01234567-1234-1234-1234-123456789abc"
    @Test fun manualPasteDropsOnlyKnownSearchContextAndUsesOfficialHttps(){
        val pasted=url.replace("https://","http://")+"?participant=%D0%90&courtAlias=mgs&caseNumber=&back=search"
        assertEquals(url,PublicMonitorLink.fromUserInput(pasted))
        assertNull(PublicMonitorLink.safeUrl(pasted))
        assertNull(PublicMonitorLink.fromUserInput(url+"?token=PRIVATE"))
        assertNull(PublicMonitorLink.fromUserInput(url+"?participant=A&participant=B"))
        assertNull(PublicMonitorLink.fromUserInput(url.replace("https://","https://name@")))
        assertNull(PublicMonitorLink.fromUserInput(url+"#fragment"))
        assertNull(PublicMonitorLink.fromUserInput("javascript:alert(1)"))
        assertNull(PublicMonitorLink.fromUserInput("https://evil.invalid/"))
    }
    @Test fun detailProjectionKeepsEveryActualRoleAndUnknownFields(){
        val names=(1..501).map{"SYN_P_$it"}
        val details=PersonalCaseDetails("preliminary","2027-01-15","00:00","SYN_ROOM",names,listOf("SYN_D"),true,501,1)
        val rows=PersonalCaseDetailPresentation.fields("SYN_CASE","SYN_COURT","First","",details,url)
        assertTrue(rows.any{it.label=="Вид заседания"&&it.value=="Предварительное заседание"})
        assertTrue(rows.any{it.label=="Дата"&&it.value=="15.01.2027"})
        assertTrue(rows.any{it.label=="Время"&&it.value=="00:00"})
        assertTrue(rows.any{it.label=="Зал / кабинет"&&it.value=="SYN_ROOM"})
        assertTrue(rows.any{it.heading&&it.label=="Истцы (501)"});assertEquals(501,rows.count{it.value.startsWith("SYN_P_")})
        assertTrue(rows.any{it.heading&&it.label=="Ответчики (1)"});assertTrue(rows.any{it.value=="SYN_D"})
        assertTrue(rows.any{it.label=="Официальная карточка"&&it.value==url})
        val unknown=PersonalCaseDetailPresentation.fields("SYN_CASE","SYN_COURT","First","",null,null)
        assertTrue(unknown.any{it.label=="Вид заседания"&&it.value=="Не указано"})
        assertTrue(unknown.any{it.value=="Нет подтверждённых сведений"});assertFalse(unknown.any{it.value=="SYN_D"})
    }

    @Test fun calendarCaptionsUseOnlyExplicitHearingTypeAndRoom(){
        val d=PersonalCaseDetails("preliminary","2027-01-15","00:00","Зал 101",emptyList(),emptyList(),false)
        assertEquals("Предварительное заседание",PersonalCaseDetailPresentation.hearingTypeLabel(d))
        assertEquals("Беседа",PersonalCaseDetailPresentation.hearingTypeLabel(d.copy(hearingType="conversation")))
        assertEquals("Судебное заседание",PersonalCaseDetailPresentation.hearingTypeLabel(d.copy(hearingType="hearing")))
        assertEquals("Зал / кабинет: Зал 101",PersonalCaseDetailPresentation.hearingRoomLabel(d))
        assertEquals("Судебное событие — вид не указан",PersonalCaseDetailPresentation.hearingTypeLabel(null))
        assertEquals("Судебное событие — вид не указан",PersonalCaseDetailPresentation.hearingTypeLabel(d.copy(hearingType="unknown")))
        assertNull(PersonalCaseDetailPresentation.hearingRoomLabel(d.copy(room="")))
        assertNull(PersonalCaseDetailPresentation.hearingRoomLabel(null))
    }
}
