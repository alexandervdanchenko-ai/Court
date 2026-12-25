package ru.danchenko.courtmonitor.core

import java.time.LocalDate
import org.junit.Assert.*
import org.junit.Test

class PersonalCalendarEditorTest {
    @Test fun allDayAndIndependentDue(){
        val e=PersonalCalendarEditor.create(LocalDate.parse("2027-01-03")).copy(title="Review",lastDay="2027-01-05",
            due="2027-01-07",reminders="30,5,30",caseRef="local:1")
        val d=e.draft()
        assertEquals("2027-01-03",d.day);assertEquals("2027-01-05",d.dayEnd)
        assertEquals("2027-01-07",d.due);assertEquals(listOf(5,30),d.reminders)
        assertEquals(d,PersonalCalendarEditor.from(d).draft())
        assertNull(e.copy(timing="none",due="",reminders="").draft().day)
    }
    @Test fun overnightTimedAndZoneRoundTrip(){
        val e=PersonalCalendarEditor(kind="meeting",title="Meeting",timing="timed",day="2027-01-03",
            lastDay="2027-01-04",startTime="22:00",endTime="01:00",zone="Europe/Moscow",location="Office")
        val d=e.draft()
        assertEquals("2027-01-03T22:00+03:00",d.start)
        assertEquals("2027-01-04T01:00+03:00",d.end)
        assertEquals(d,PersonalCalendarEditor.from(d).draft())
        assertNull(d.day)
    }
    @Test fun invalidMissingAndAmbiguousTimesDoNotGuess(){
        val e=PersonalCalendarEditor(kind="meeting",title="Meeting",timing="timed",day="2027-03-28",
            startTime="02:30",endTime="04:00",zone="Europe/Berlin")
        for(bad in listOf(e,e.copy(day="2027-10-31"),e.copy(zone="Europe/Moscow",endTime="02:00"),
            e.copy(zone="Europe/Moscow",day="bad"),e.copy(timing="none"),e.copy(title=""),
            e.copy(kind="note",due="2027-03-29"),
            e.copy(zone="Europe/Moscow",reminders="99999")))
            assertThrows(RuntimeException::class.java){bad.draft()}
    }
    @Test fun keepOriginalLinkAndNotes(){
        val d=PersonalCalendarDraft("note","Case note","private",caseRef="opaque-exact",category="x",location="y")
        val edit=PersonalCalendarEditor.from(d).copy(title="Revised").draft()
        assertEquals("opaque-exact",edit.caseRef);assertEquals("private",edit.notes)
        assertEquals("x",edit.category);assertEquals("y",edit.location)
    }
}
