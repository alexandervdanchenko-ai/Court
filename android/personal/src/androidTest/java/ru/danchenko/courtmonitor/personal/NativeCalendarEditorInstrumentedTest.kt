package ru.danchenko.courtmonitor.personal

import android.content.Intent
import android.provider.CalendarContract
import android.provider.CalendarContract.Events
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.time.Instant
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.NativeCalendarHandoff
import ru.danchenko.courtmonitor.core.PersonalCalendarDraft
import ru.danchenko.courtmonitor.core.PersonalCalendarRecord
import ru.danchenko.courtmonitor.core.PersonalCaseDetails
import ru.danchenko.courtmonitor.core.PersonalReaderCase

@RunWith(AndroidJUnit4::class)
class NativeCalendarEditorInstrumentedTest {
    @Test fun meetingIntentOpensEditorWithoutPrivateExtras() {
        val record=PersonalCalendarRecord("00000000-0000-0000-0000-000000000001",1,100,
            PersonalCalendarDraft("meeting","Synthetic appointment",notes="private notes",day="2027-01-21",location="private place"))
        val intent=NativeCalendarEditor.intent(NativeCalendarHandoff.meeting(record)!!)
        assertEquals(Intent.ACTION_INSERT,intent.action)
        assertEquals(Events.CONTENT_URI,intent.data)
        assertEquals("Synthetic appointment",intent.getStringExtra(Events.TITLE))
        assertTrue(intent.getBooleanExtra(CalendarContract.EXTRA_EVENT_ALL_DAY,false))
        assertEquals(Instant.parse("2027-01-21T00:00:00Z").toEpochMilli(),intent.getLongExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME,-1))
        assertEquals(Instant.parse("2027-01-22T00:00:00Z").toEpochMilli(),intent.getLongExtra(CalendarContract.EXTRA_EVENT_END_TIME,-1))
        assertFalse(intent.hasExtra(Events.DESCRIPTION));assertFalse(intent.hasExtra(Events.EVENT_LOCATION))
        assertEquals(0,intent.flags)
    }
    @Test fun publicTimedHearingIntentKeepsExplicitStartAndNoInventedEnd() {
        val url="https://mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-0000-0000-000000000001"
        val date="2027-01-21"
        val c=PersonalReaderCase("33-123/2027","Московский городской суд","Апелляция","$date 09:30","a".repeat(64),url,null,
            PersonalCaseDetails("hearing",date,"09:30","201",listOf("Do not transmit"),emptyList(),false))
        val intent=NativeCalendarEditor.intent(NativeCalendarHandoff.publicHearing(c)!!)
        assertEquals(Intent.ACTION_INSERT,intent.action)
        assertFalse(intent.getBooleanExtra(CalendarContract.EXTRA_EVENT_ALL_DAY,true))
        assertEquals("Europe/Moscow",intent.getStringExtra(Events.EVENT_TIMEZONE))
        assertFalse(intent.hasExtra(CalendarContract.EXTRA_EVENT_END_TIME))
        assertTrue(intent.getStringExtra(Events.DESCRIPTION)!!.contains(url))
        assertFalse(intent.getStringExtra(Events.DESCRIPTION)!!.contains("Do not transmit"))
    }

    @Test fun datedNoteIntentIncludesBodyOnlyWithExplicitChoice() {
        val record=PersonalCalendarRecord("00000000-0000-0000-0000-000000000001",1,100,
            PersonalCalendarDraft("note","Synthetic note",notes="Synthetic note body",day="2027-01-21",location="private place"))
        val minimal=NativeCalendarEditor.intent(NativeCalendarHandoff.note(record)!!)
        assertEquals(Intent.ACTION_INSERT,minimal.action);assertEquals(Events.CONTENT_URI,minimal.data)
        assertFalse(minimal.hasExtra(Events.DESCRIPTION));assertFalse(minimal.hasExtra(Events.EVENT_LOCATION))
        val full=NativeCalendarEditor.intent(NativeCalendarHandoff.note(record,true)!!)
        assertEquals("Synthetic note body",full.getStringExtra(Events.DESCRIPTION))
        assertFalse(full.hasExtra(Events.EVENT_LOCATION));assertEquals(0,full.flags)
        assertTrue(full.getBooleanExtra(CalendarContract.EXTRA_EVENT_ALL_DAY,false))
        assertEquals(Instant.parse("2027-01-21T00:00:00Z").toEpochMilli(),full.getLongExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME,-1))
    }
}
