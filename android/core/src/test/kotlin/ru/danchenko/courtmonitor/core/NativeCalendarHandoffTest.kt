package ru.danchenko.courtmonitor.core

import java.time.Instant
import org.junit.Assert.*
import org.junit.Test

class NativeCalendarHandoffTest {
    private val url="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-0000-0000-000000000001"
    private val date="2027-01-21"
    private val details=PersonalCaseDetails("preliminary",date,"09:30","201",listOf("Private Plaintiff"),listOf("Private Defendant"),true)
    private val case=PersonalReaderCase("33-123/2027","Московский городской суд","Апелляция","$date 09:30",
        "a".repeat(64),url,null,details)
    @Test fun `verified source clock maps in known court zone no invented end or parties`() {
        val draft=NativeCalendarHandoff.publicHearing(case)!!
        assertFalse(draft.allDay)
        assertEquals(Instant.parse("2027-01-21T06:30:00Z").toEpochMilli(),draft.beginMillis)
        assertNull(draft.endMillis);assertEquals("Europe/Moscow",draft.zoneId)
        assertTrue(draft.title.contains("Предварительное заседание"))
        assertTrue(draft.location!!.contains("201"));assertTrue(draft.description!!.contains(url))
        assertFalse(draft.preview.contains("Private Plaintiff"));assertFalse(draft.description!!.contains("Private Defendant"))
        assertFalse(draft.toString().contains(url))
    }
    @Test fun `date only and unknown zone are explicit date markers not midnight appointments`() {
        val missing=NativeCalendarHandoff.publicHearing(case.copy(nextHearing=date,details=details.copy(hearingTime=null)))!!
        assertTrue(missing.allDay);assertEquals("UTC",missing.zoneId)
        assertEquals(Instant.parse("2027-01-21T00:00:00Z").toEpochMilli(),missing.beginMillis)
        assertEquals(Instant.parse("2027-01-22T00:00:00Z").toEpochMilli(),missing.endMillis)
        assertTrue(missing.description!!.contains("Время не указано"))
        val other=case.copy(publicUrl="https://court.example.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123",
            courtName="Суд другого региона",instance="первая инстанция")
        val unknown=NativeCalendarHandoff.publicHearing(other)!!
        assertTrue(unknown.allDay);assertTrue(unknown.description!!.contains("09:30"))
        assertTrue(unknown.description!!.contains("не подтверждены"))
        val explicitMidnight=NativeCalendarHandoff.publicHearing(case.copy(nextHearing="$date 00:00",details=details.copy(hearingTime="00:00")))!!
        assertFalse(explicitMidnight.allDay);assertEquals(Instant.parse("2027-01-20T21:00:00Z").toEpochMilli(),explicitMidnight.beginMillis)
    }
    @Test fun `uncorroborated legacy unsafe URL and conflicting date clock cannot export`() {
        for (row in listOf(case.copy(details=null),case.copy(publicUrl=url+"?participant=Private"),case.copy(caseRef=null),
            case.copy(nextHearing="2027-01-22 09:30"),case.copy(nextHearing="$date 10:30"),case.copy(number="bad\nname"),
            case.copy(details=details.copy(hearingDate=null,hearingTime=null)))) assertNull(NativeCalendarHandoff.publicHearing(row))
    }
    @Test fun `saved meeting uses exact offsets and strips private fields`() {
        val d=PersonalCalendarDraft("meeting","User appointment",notes="private note",start="2027-01-21T09:30:00+03:00",
            end="2027-01-21T10:15:00+03:00",tzid="Europe/Moscow",caseRef="private case",category="private category",
            location="private place",reminders=listOf(30))
        val rec=PersonalCalendarRecord("00000000-0000-0000-0000-000000000001",1,100,d)
        val export=NativeCalendarHandoff.meeting(rec)!!
        assertEquals(Instant.parse("2027-01-21T06:30:00Z").toEpochMilli(),export.beginMillis)
        assertEquals(Instant.parse("2027-01-21T07:15:00Z").toEpochMilli(),export.endMillis)
        assertNull(export.description);assertNull(export.location);assertFalse(export.preview.contains("private"))
        val days=d.copy(day=date,dayEnd="2027-01-23",start=null,end=null,tzid=null)
        assertEquals(Instant.parse("2027-01-24T00:00:00Z").toEpochMilli(),NativeCalendarHandoff.meeting(rec.copy(draft=days))!!.endMillis)
        assertNull(NativeCalendarHandoff.meeting(rec.copy(draft=d.copy(status="cancelled"))))
        assertNull(NativeCalendarHandoff.meeting(rec.copy(draft=null)))
        assertNull(NativeCalendarHandoff.meeting(rec.copy(draft=d.copy(kind="task"))))
    }

    @Test fun `dated note keeps exact days and text only if explicitly included`() {
        val d=PersonalCalendarDraft("note","Synthetic title",notes="Synthetic text\nSecond line",day=date,dayEnd="2027-01-23",
            caseRef="private-case",category="private-category",location="private-room",reminders=listOf(20))
        val rec=PersonalCalendarRecord("00000000-0000-0000-0000-000000000001",1,100,d)
        val minimal=NativeCalendarHandoff.note(rec)!!
        assertTrue(minimal.allDay);assertEquals("UTC",minimal.zoneId)
        assertEquals(Instant.parse("2027-01-21T00:00:00Z").toEpochMilli(),minimal.beginMillis)
        assertEquals(Instant.parse("2027-01-24T00:00:00Z").toEpochMilli(),minimal.endMillis)
        assertNull(minimal.description);assertFalse(minimal.preview.contains(d.notes));assertNull(minimal.location)
        val full=NativeCalendarHandoff.note(rec,true)!!
        assertEquals(d.notes,full.description);assertTrue(full.preview.contains(d.notes))
        for(privateValue in listOf(d.caseRef!!,d.category,d.location))assertFalse(full.preview.contains(privateValue))
        assertNull(full.location);assertEquals(minimal.beginMillis,full.beginMillis);assertEquals(minimal.endMillis,full.endMillis)
        assertFalse(full.toString().contains(d.notes))
    }
    @Test fun `timed note exact offset and no undated cancelled or deleted export`() {
        val d=PersonalCalendarDraft("note","Synthetic note",notes="SYN",start="2027-01-21T09:30:00+03:00",
            end="2027-01-21T10:15:00+03:00",tzid="Europe/Moscow")
        val rec=PersonalCalendarRecord("00000000-0000-0000-0000-000000000001",1,100,d)
        val out=NativeCalendarHandoff.note(rec,true)!!
        assertFalse(out.allDay);assertEquals("Europe/Moscow",out.zoneId)
        assertEquals(Instant.parse("2027-01-21T06:30:00Z").toEpochMilli(),out.beginMillis)
        assertEquals(Instant.parse("2027-01-21T07:15:00Z").toEpochMilli(),out.endMillis)
        assertNull(NativeCalendarHandoff.note(rec.copy(draft=d.copy(start=null,end=null,tzid=null)),true))
        assertNull(NativeCalendarHandoff.note(rec.copy(draft=d.copy(status="cancelled")),true))
        assertNull(NativeCalendarHandoff.note(rec.copy(draft=null),true))
        assertNull(NativeCalendarHandoff.note(rec.copy(draft=d.copy(kind="task")),true))
        assertNull(NativeCalendarHandoff.meeting(rec))
    }

    @Test fun `calendar handoff requires same saved id revision and full draft after confirmation`() {
        val d=PersonalCalendarDraft("note","Synthetic title",notes="Synthetic text",day=date)
        val rec=PersonalCalendarRecord("00000000-0000-0000-0000-000000000001",1,100,d)
        assertTrue(NativeCalendarHandoff.currentSaved(rec,listOf(rec)))
        for(fresh in listOf(emptyList(),listOf(rec,rec),listOf(rec.copy(version=2)),listOf(rec.copy(id="other")),
            listOf(rec.copy(draft=null)),listOf(rec.copy(draft=d.copy(status="cancelled"))),
            listOf(rec.copy(draft=d.copy(notes="Changed text"))),listOf(rec.copy(updatedAt=101))))
            assertFalse(NativeCalendarHandoff.currentSaved(rec,fresh))
    }
    @Test fun `independent calendar handoff requires exact current observation not only date and case link`() {
        val expected=IndependentCalendarEntry(case,1_800_000_000L)
        assertTrue(NativeCalendarHandoff.currentIndependent(expected,listOf(expected)))
        for(current in listOf(emptyList(),listOf(expected,expected),listOf(expected.copy(checkedAt=expected.checkedAt+1)),
            listOf(expected.copy(case=case.copy(caseRef="b".repeat(64)))),listOf(expected.copy(case=case.copy(number="33-999/2027"))),
            listOf(expected.copy(case=case.copy(details=details.copy(room="Moved room")))),
            listOf(expected.copy(case=case.copy(nextHearing="$date 10:30",details=details.copy(hearingTime="10:30"))))))
            assertFalse(NativeCalendarHandoff.currentIndependent(expected,current))
    }
}
