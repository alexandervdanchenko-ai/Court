package ru.danchenko.courtmonitor.personal

import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.time.LocalDate
import java.time.LocalTime
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.PersonalReaderCase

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
        assertEquals(listOf("1","2","4","3"),day.days[0].entries.map{it.case.number})
        assertEquals(4,day.counts[today])
        val month=index.select(AgendaMode.MONTH,today,today,"")
        assertEquals(listOf(LocalDate.of(2026,12,20),today),month.days.map{it.date})
        assertTrue(CalendarAgenda.groupTitle(month.days[0].date,today).contains("уже прошла"))
        val upcoming=index.select(AgendaMode.UPCOMING,today,today,"")
        assertEquals(listOf(today,LocalDate.of(2027,1,11)),upcoming.days.map{it.date})
        assertEquals(5,upcoming.days.sumOf{it.entries.size})
        assertEquals(1,index.select(AgendaMode.DAY,today,today,"4").days.single().entries.size)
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
}
