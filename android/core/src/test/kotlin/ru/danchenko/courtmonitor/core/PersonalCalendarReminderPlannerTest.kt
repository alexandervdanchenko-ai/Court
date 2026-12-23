package ru.danchenko.courtmonitor.core

import java.time.Instant
import java.time.LocalTime
import org.junit.Assert.*
import org.junit.Test

class PersonalCalendarReminderPlannerTest {
    private val whenDue=Instant.parse("2027-01-03T06:00:00Z")
    private val policy=PersonalReminderPolicy(enabled=true)
    private fun record(index:Int,draft:PersonalCalendarDraft?,revision:Long=1)=PersonalCalendarRecord(
        "00000000-0000-0000-0000-"+index.toString().padStart(12,'0'),revision,100,draft)
    private fun dayTask(offsets:List<Int> = listOf(0))=PersonalCalendarDraft("task","Private",due="2027-01-03",reminders=offsets)
    @Test fun defaultOffAndOneNearestBatch(){
        val state=PersonalCalendarState(listOf(record(1,dayTask(listOf(0,30,30))),record(2,dayTask(listOf(30)))))
        val now=whenDue.minusSeconds(3600)
        assertNull(PersonalCalendarReminderPlanner.next(state,PersonalReminderPolicy(),now))
        val batch=PersonalCalendarReminderPlanner.next(state,policy,now)!!
        assertEquals(whenDue.minusSeconds(1800),batch.at)
        assertEquals(2,batch.occurrences.size)
        val next=PersonalCalendarReminderPlanner.next(state,policy,batch.at,batch.occurrences.map{it.key}.toSet())!!
        assertEquals(whenDue,next.at);assertEquals(1,next.occurrences.size)
    }
    @Test fun scheduledBeforeDueAndTimedWallClock(){
        val task=PersonalCalendarDraft("task","Scoped",day="2027-01-02",due="2027-01-03",reminders=listOf(0))
        val timed=PersonalCalendarDraft("meeting","Meet",start="2027-01-02T08:00:00+05:00",
            end="2027-01-02T09:00:00+05:00",tzid="Asia/Yekaterinburg",reminders=listOf(15))
        val state=PersonalCalendarState(listOf(record(1,task),record(2,timed)))
        val planned=PersonalCalendarReminderPlanner.next(state,policy,Instant.parse("2027-01-01T00:00:00Z"))!!
        assertEquals(Instant.parse("2027-01-02T02:45:00Z"),planned.at)
        val next=PersonalCalendarReminderPlanner.next(state,policy,planned.at.plusSeconds(1))!!
        assertEquals(Instant.parse("2027-01-02T06:00:00Z"),next.at)
    }
    @Test fun staleEditedDeletedAndCompletedNeverDelivered(){
        val r=record(1,dayTask())
        val original=PersonalCalendarState(listOf(r))
        val alarm=PersonalCalendarReminderPlanner.next(original,policy,whenDue.minusSeconds(1))!!
        for(changed in listOf(r.copy(draft=null),r.copy(version=2),r.copy(draft=r.draft!!.copy(status="completed")),
            r.copy(draft=r.draft!!.copy(status="cancelled"))))
            assertTrue(PersonalCalendarReminderPlanner.due(PersonalCalendarState(listOf(changed)),policy,alarm,whenDue).isEmpty())
        assertTrue(PersonalCalendarReminderPlanner.due(original,policy.copy(enabled=false),alarm,whenDue).isEmpty())
        assertTrue(PersonalCalendarReminderPlanner.due(original,policy.copy(dayTime=LocalTime.of(10,0)),alarm,whenDue).isEmpty())
        assertTrue(PersonalCalendarReminderPlanner.due(original,policy,alarm,whenDue.minusSeconds(1)).isEmpty())
        assertTrue(PersonalCalendarReminderPlanner.due(original,policy,alarm,whenDue.plusSeconds(901)).isEmpty())
        assertEquals(1,PersonalCalendarReminderPlanner.due(original,policy,alarm,whenDue.plusSeconds(900)).size)
    }
    @Test fun priorReceiptsAndMissedNeverRepeat(){
        val state=PersonalCalendarState(listOf(record(1,dayTask())))
        val batch=PersonalCalendarReminderPlanner.next(state,policy,whenDue.minusSeconds(1))!!
        val key=batch.occurrences.single().key
        val seen=setOf(key,"old")
        assertTrue(PersonalCalendarReminderPlanner.due(state,policy,batch,whenDue,seen).isEmpty())
        assertNull(PersonalCalendarReminderPlanner.next(state,policy,whenDue,seen))
        assertEquals(setOf(key),PersonalCalendarReminderPlanner.retainReceipts(state,policy,seen,whenDue))
        assertTrue(PersonalCalendarReminderPlanner.retainReceipts(state,policy,seen,whenDue.plusSeconds(901)).isEmpty())
        assertNull(PersonalCalendarReminderPlanner.next(state,policy,whenDue.plusSeconds(1)))
    }
    @Test fun actualDstResolutionForDateOnlyUserTime(){
        val p=policy.copy(dayTime=LocalTime.of(2,30),dayZone="Europe/Berlin")
        val state=PersonalCalendarState(listOf(record(1,PersonalCalendarDraft("note","Private",day="2027-03-28",reminders=listOf(0)))))
        val event=PersonalCalendarReminderPlanner.next(state,p,Instant.parse("2027-03-27T00:00:00Z"))!!
        assertEquals(Instant.parse("2027-03-28T01:30:00Z"),event.at)
    }
}
