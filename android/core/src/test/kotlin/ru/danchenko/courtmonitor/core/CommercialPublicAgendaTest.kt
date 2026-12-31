package ru.danchenko.courtmonitor.core

import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import org.junit.Assert.*
import org.junit.Test

class CommercialPublicAgendaTest {
    private val anchor = LocalDate.of(2028,2,29)
    private fun row(name: String, raw: String) = PersonalReaderCase(name,"Synthetic Court","Synthetic instance",raw)
    private fun agenda(vararg rows: PersonalReaderCase) = CommercialPublicAgenda.create(rows.toList())!!
    private fun selected(vararg rows: PersonalReaderCase) =
        agenda(*rows).select(CommercialAgendaPeriod.CASES,anchor).rows

    @Test fun v3OnlyAndRedacted() {
        val original = row("SYNTH-01","2028-02-29 10:15")
        assertNull(CommercialPublicAgenda.create(listOf(original.copy(caseRef="synthetic-ref"))))
        assertNull(CommercialPublicAgenda.create(listOf(original.copy(publicUrl="https://example.invalid"))))
        assertNull(CommercialPublicAgenda.create(listOf(original.copy(uid="synthetic-uid"))))
        assertNull(CommercialPublicAgenda.create(listOf(original.copy(details=PersonalCaseDetails(
            "hearing","2028-02-29","10:15","Synthetic Room",emptyList(),emptyList(),false)))))
        assertFalse(selected(original).first().toString().contains("SYNTH"))
        assertNull(CommercialPublicAgenda.create(listOf(original.copy(number="Control\u202e"))))
        assertNull(CommercialPublicAgenda.create(listOf(original.copy(courtName="x".repeat(513)))))
    }
    @Test fun preservesCivilClockDoesNotInventMidnightOrTimezone() {
        val rows=selected(row("A","2028-02-29 10:15"),row("B","29.02.2028"),
            row("C","2028-02-29 00:00"),row("D","2028-02-29 10:15+03:00"),
            row("E","2028-02-29 29:99"),row("F","2027-02-29"),row("G",""))
        assertEquals(anchor,rows[0].hearingDate)
        assertEquals(LocalTime.of(10,15),rows[0].hearingTime)
        assertEquals(CommercialAgendaClock.PROVIDED,rows[0].clock)
        assertEquals(CommercialAgendaClock.NOT_PROVIDED,rows[1].clock)
        assertEquals(LocalTime.MIDNIGHT,rows[2].hearingTime)
        assertEquals(CommercialAgendaClock.PROVIDED,rows[2].clock)
        for (i in 3..4) { assertEquals(anchor,rows[i].hearingDate); assertNull(rows[i].hearingTime)
            assertEquals(CommercialAgendaClock.UNCONFIRMED,rows[i].clock) }
        assertNull(rows[5].hearingDate); assertTrue(rows[5].dateUnrecognized)
        assertNull(rows[6].hearingDate); assertFalse(rows[6].dateUnrecognized)
        assertEquals(LocalDate.of(2028,3,1),CommercialPublicAgenda.referenceDate(Instant.parse("2028-02-29T21:30:00Z")))
    }
    @Test fun canonicalClockOrderKnownBeforeUnknownOnSameDay() {
        val same = row("LATER","2028-02-29 09:15")
        val agenda=agenda(row("UNKNOWN","2028-02-29"),same,row("MIDNIGHT","2028-02-29 00:00"),
            row("MALFORMED","2028-02-29 99:99"),same)
        for (period in listOf(CommercialAgendaPeriod.DAY,CommercialAgendaPeriod.WEEK,CommercialAgendaPeriod.MONTH)) {
            val rows=agenda.select(period,anchor).rows
            assertEquals(listOf("MIDNIGHT","LATER","LATER","MALFORMED","UNKNOWN"),rows.map{it.number})
            assertEquals(listOf(CommercialAgendaClock.PROVIDED,CommercialAgendaClock.PROVIDED,
                CommercialAgendaClock.PROVIDED,CommercialAgendaClock.UNCONFIRMED,
                CommercialAgendaClock.NOT_PROVIDED),rows.map{it.clock})
            assertEquals(LocalTime.MIDNIGHT,rows.first().hearingTime)
        }
    }
    @Test fun defaultDateFollowsMoscowMidnightWithoutInventingCourtTimezone() {
        val before=Instant.parse("2028-02-29T20:59:59Z")
        val midnight=Instant.parse("2028-02-29T21:00:00Z")
        val yesterday=CommercialAgendaAnchor.current(before)
        val today=yesterday.refreshed(midnight)
        val agenda=agenda(row("YESTERDAY","2028-02-29 23:59"),row("TODAY","2028-03-01 00:00"))
        assertEquals(LocalDate.of(2028,2,29),yesterday.date)
        assertEquals(LocalDate.of(2028,3,1),today.date)
        assertTrue(today.followsReference)
        assertEquals("29.02.2028 (период МСК)",CommercialPublicAgenda.periodLabel(CommercialAgendaPeriod.DAY,yesterday.date))
        assertEquals("01.03.2028 (период МСК)",CommercialPublicAgenda.periodLabel(CommercialAgendaPeriod.DAY,today.date))
        assertEquals(listOf("YESTERDAY"),agenda.select(CommercialAgendaPeriod.DAY,yesterday.date).rows.map{it.number})
        val rows=agenda.select(CommercialAgendaPeriod.DAY,today.date).rows
        assertEquals(listOf("TODAY"),rows.map{it.number})
        assertEquals(LocalTime.MIDNIGHT,rows.single().hearingTime)
    }
    @Test fun explicitNavigationRemainsFixedAcrossMidnightAndShiftUsesFreshDefault() {
        val before=Instant.parse("2028-02-29T20:59:59Z")
        val midnight=Instant.parse("2028-02-29T21:00:00Z")
        val default=CommercialAgendaAnchor.current(before)
        val fixed=default.shifted(CommercialAgendaPeriod.DAY,-1,before)
        assertFalse(fixed.followsReference)
        assertEquals(LocalDate.of(2028,2,28),fixed.refreshed(midnight).date)
        // First user navigation after midnight applies to the actual default day.
        val next=default.shifted(CommercialAgendaPeriod.DAY,1,midnight)
        assertEquals(LocalDate.of(2028,3,2),next.date)
        assertFalse(next.followsReference)
        assertEquals(default.refreshed(midnight),default.shifted(CommercialAgendaPeriod.CASES,1,midnight))
    }
    @Test fun yearBoundaryLabelAndFilterShareExactRange() {
        val yearEnd=LocalDate.of(2027,12,31)
        val newYear=LocalDate.of(2028,1,1)
        val agenda=agenda(row("PREV","2027-12-26"),row("START","2027-12-27"),
            row("YEAR-END","2027-12-31"),row("NEW-YEAR","2028-01-01"),
            row("END","2028-01-02"),row("NEXT","2028-01-03"))
        val week=CommercialPublicAgenda.periodLabel(CommercialAgendaPeriod.WEEK,yearEnd)
        assertEquals("27.12.2027 – 02.01.2028 (период МСК)",week)
        assertEquals(week,CommercialPublicAgenda.periodLabel(CommercialAgendaPeriod.WEEK,newYear))
        assertEquals(listOf("START","YEAR-END","NEW-YEAR","END"),agenda.select(CommercialAgendaPeriod.WEEK,newYear).rows.map{it.number})
        assertEquals("01.2028 (период МСК)",CommercialPublicAgenda.periodLabel(CommercialAgendaPeriod.MONTH,newYear))
        assertEquals(listOf("NEW-YEAR","END","NEXT"),agenda.select(CommercialAgendaPeriod.MONTH,newYear).rows.map{it.number})
        assertEquals("",CommercialPublicAgenda.periodLabel(CommercialAgendaPeriod.CASES,newYear))
    }
    @Test fun dayWeekMonthAndUnknownDatesDoNotInventEventsOrDedup() {
        val same = row("SYNTH-DUP","2028-02-29 11:15")
        val agenda=agenda(same,row("SYNTH-START","2028-02-28"),same,
            row("SYNTH-NEXT","2028-03-01 09:00"),row("SYNTH-PREV","2028-02-21"),
            row("SYNTH-UNKNOWN","unknown"),row("SYNTH-EMPTY",""))
        val all=agenda.select(CommercialAgendaPeriod.CASES,anchor)
        assertEquals(7,all.rows.size); assertEquals(2,all.unknownDateCount)
        assertEquals(2,agenda.select(CommercialAgendaPeriod.DAY,anchor).rows.size)
        assertEquals(listOf("SYNTH-START","SYNTH-DUP","SYNTH-DUP","SYNTH-NEXT"),
            agenda.select(CommercialAgendaPeriod.WEEK,anchor).rows.map{it.number})
        assertEquals(4,agenda.select(CommercialAgendaPeriod.MONTH,anchor).rows.size)
        assertEquals(2,agenda.select(CommercialAgendaPeriod.MONTH,anchor).unknownDateCount)
        assertTrue(agenda.select(CommercialAgendaPeriod.DAY,anchor.plusDays(9)).rows.isEmpty())
        assertEquals(LocalDate.of(2028,3,29),CommercialPublicAgenda.shift(CommercialAgendaPeriod.MONTH,anchor,1))
        assertEquals(LocalDate.of(1900,1,1),CommercialPublicAgenda.shift(CommercialAgendaPeriod.DAY,LocalDate.of(1900,1,1),-1))
    }
}
