package ru.danchenko.courtmonitor.personal

import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.PersonalReaderCase
import ru.danchenko.courtmonitor.core.PersonalReaderSnapshot

@RunWith(AndroidJUnit4::class)
class CalendarAgendaInstrumentedTest {
    private val today=LocalDate.of(2026,12,23)
    private fun c(number:String,date:String,court:String="Суд")=PersonalReaderCase(number,court,"Первая",date)

    @Test fun dateOnlyAndAmbiguousTimesDoNotBecomeMidnight() {
        val iso=CalendarAgenda.parse("2026-12-23")!!
        assertEquals(today,iso.date)
        assertNull(iso.time)
        assertEquals(HearingTime.NOT_PROVIDED,iso.timeState)
        assertTrue(CalendarAgenda.title(iso).contains("время не указано"))
        val local=CalendarAgenda.parse("23.12.2026 9:05")!!
        assertEquals(LocalTime.of(9,5),local.time)
        assertEquals("09:05",local.timeLabel())
        for(raw in listOf("2026-12-23 00:00","2026-12-23 25:99","2026-12-23 unknown 10:45")) {
            val value=CalendarAgenda.parse(raw)!!
            assertNull(value.time)
            assertEquals(HearingTime.UNCONFIRMED,value.timeState)
            assertFalse(value.timeLabel().contains("00:00"))
        }
        assertNull(CalendarAgenda.parse("2026-02-30 10:00"))
        assertNull(CalendarAgenda.parse("31.02.2026"))
        assertNull(CalendarAgenda.parse(""))
    }

    @Test fun groupsOverlapPreservedAndFilterIsLocal() {
        val index=AgendaIndex(listOf(
            c("3","2026-12-23 10:00","Арбитраж"),
            c("1","2026-12-23","Арбитраж"),
            c("2","2026-12-23 9:00","Арбитраж"),
            c("4","2026-12-23 09:00","Арбитраж"),
            c("past","2026-12-20 11:00"),
            c("later","2027-01-11 13:15"),
            c("invalid","bad"),
        ))
        val day=index.select(AgendaMode.DAY,today,today,"АРБИТРАЖ")
        assertEquals(1,day.days.size)
        assertEquals(listOf("2","4","3","1"),day.days[0].entries.map{it.case.number})
        assertEquals(4,day.counts[today])
        val month=index.select(AgendaMode.MONTH,today,today,"")
        assertEquals(listOf(LocalDate.of(2026,12,20),today),month.days.map{it.date})
        assertTrue(CalendarAgenda.groupTitle(month.days[0].date,today).contains("уже прошла"))
        val upcoming=index.select(AgendaMode.UPCOMING,today,today,"")
        assertEquals(listOf(today,LocalDate.of(2027,1,11)),upcoming.days.map{it.date})
        assertEquals(5,upcoming.days.sumOf{it.entries.size})
        assertEquals(1,index.select(AgendaMode.DAY,today,today,"4").days.single().entries.size)
    }

    @Test fun civilDateAndClockDoNotShiftAcrossDstOrMoscowMidnight() {
        // European DST dates are civil court times, not instants in the phone's zone.
        for(raw in listOf("2026-03-29 02:30","2026-10-25 02:30")) {
            val value=CalendarAgenda.parse(raw)!!
            assertEquals(LocalTime.of(2,30),value.time)
            assertEquals(raw.take(10),value.date.toString())
        }
        assertEquals(LocalDate.of(2026,3,29),CalendarAgenda.referenceDate(Instant.parse("2026-03-28T21:00:00Z")))
        assertEquals(LocalDate.of(2026,3,28),CalendarAgenda.referenceDate(Instant.parse("2026-03-28T20:59:59Z")))
        assertEquals(HearingTime.UNCONFIRMED,CalendarAgenda.parse("2026-03-29 02:30+02:00")!!.timeState)
        assertTrue(CalendarAgenda.BASIS_NOTICE.contains("часовой пояс заседания не передан"))
        assertTrue(CalendarAgenda.BASIS_NOTICE.contains("по Москве"))
    }

    @Test fun malformedDateAndStaleDetailAreExplicit() {
        assertNull(CalendarAgenda.hearingLabel(""))
        assertTrue(CalendarAgenda.hearingLabel("bad")!!.contains("не распознана"))
        val index=AgendaIndex(listOf(c("1","bad"),c("2",""),c("3","2026-12-23")))
        assertEquals(1,index.unrecognizedCount)
        assertEquals(1,index.select(AgendaMode.DAY,today,today,"").days.single().entries.size)
        val now=Instant.parse("2026-12-23T12:00:00Z").epochSecond
        val old=PersonalReaderSnapshot(now-3601,emptyList())
        val fresh=PersonalReaderSnapshot(now-3600,emptyList())
        assertTrue(CalendarAgenda.snapshotNotice(old,now).contains("старше часа"))
        assertTrue(CalendarAgenda.snapshotNotice(old,now).contains("(МСК)"))
        assertFalse(CalendarAgenda.snapshotNotice(fresh,now).contains("старше часа"))
        assertTrue(CalendarAgenda.snapshotNotice(fresh,now).contains("не подтверждение"))
    }

    @Test fun mondayFirstMonthWeekAndNavigation() {
        val week=CalendarAgenda.range(AgendaMode.WEEK,today,today)
        assertEquals(LocalDate.of(2026,12,21),week.first)
        assertEquals(LocalDate.of(2026,12,27),week.last)
        val cells=CalendarAgenda.cells(AgendaMode.MONTH,today,today,mapOf(today to 3))
        assertEquals(42,cells.size)
        assertEquals(LocalDate.of(2026,11,30),cells.first().date)
        assertFalse(cells.first().inPeriod)
        assertEquals(3,cells.single{it.date==today}.count)
        assertEquals(7,CalendarAgenda.cells(AgendaMode.WEEK,today,today,emptyMap()).size)
        assertEquals(LocalDate.of(2027,1,23),CalendarAgenda.shift(AgendaMode.MONTH,today,1))
        assertEquals(LocalDate.of(2026,12,30),CalendarAgenda.shift(AgendaMode.WEEK,today,1))
        assertEquals(today,CalendarAgenda.shift(AgendaMode.UPCOMING,today,1))
    }

    private fun views(v:View):List<View> = listOf(v)+
        (if(v is ViewGroup)(0 until v.childCount).flatMap{views(v.getChildAt(it))} else emptyList())

    @Test fun calendarTabHasNoUnverifiedDataOrPayments() {
        assertTrue(BuildConfig.PERSONAL_ORIGIN.isEmpty())
        ActivityScenario.launch(PersonalActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val calendarButton=views(activity.window.decorView).filterIsInstance<Button>()
                    .single{it.text.toString()=="Календарь"}
                calendarButton.performClick()
                val labels=views(activity.window.decorView).filterIsInstance<TextView>().map{it.text.toString()}
                assertTrue(labels.any{it=="Календарь заседаний"})
                assertTrue(labels.any{it.contains("Календарь не показан")})
                assertFalse(labels.any{it.contains("Оплатить") || it.contains("Продлить")})
            }
        }
    }
    @Test fun v5ExplicitMidnightPrecedesKnownThenUnknown(){
        val details=ru.danchenko.courtmonitor.core.PersonalCaseDetails("preliminary","2026-12-23","00:00","SYN_ROOM",emptyList(),emptyList(),false)
        val midnight=c("MIDNIGHT","2026-12-23").copy(details=details)
        val known=c("KNOWN","2026-12-23 09:00")
        val missing=c("UNKNOWN","2026-12-23")
        val legacy=c("LEGACY","2026-12-23 00:00")
        val index=AgendaIndex(listOf(missing,known,midnight,known,legacy))
        for(mode in listOf(AgendaMode.DAY,AgendaMode.WEEK,AgendaMode.MONTH)) {
            val entries=index.select(mode,today,today,"").days.single().entries
            assertEquals(listOf("MIDNIGHT","KNOWN","KNOWN","LEGACY","UNKNOWN"),entries.map{it.case.number})
            assertEquals(LocalTime.MIDNIGHT,entries.first().slot.time)
            assertEquals(HearingTime.UNCONFIRMED,entries[3].slot.timeState)
        }
    }

    @Test fun v5AuthoritativePublicDateAndMidnightStayExact(){
        val details=ru.danchenko.courtmonitor.core.PersonalCaseDetails("preliminary","2027-01-15","00:00","SYN_ROOM",listOf("SYN_P"),listOf("SYN_D"),true)
        val trial=ru.danchenko.courtmonitor.core.PersonalReaderCase("SYN_CASE","SYN_COURT","First","2027-01-14 10:00",details=details)
        val slot=CalendarAgenda.slot(trial)!!
        assertEquals(java.time.LocalDate.parse("2027-01-15"),slot.date)
        assertEquals("00:00",slot.timeLabel());assertEquals(HearingTime.KNOWN,slot.timeState)
        val missing=CalendarAgenda.slot(trial.copy(details=details.copy(hearingTime=null)))!!
        assertEquals(HearingTime.NOT_PROVIDED,missing.timeState)
    }

}
