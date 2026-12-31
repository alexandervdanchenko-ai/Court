package ru.danchenko.courtmonitor.core

import java.time.LocalDate
import java.time.LocalTime
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Only synthetic display rows. No account, pairing, network or device access. */
class CommercialHearingLabelTest {
    private fun row(raw: String): CommercialPublicCaseRow {
        val agenda = requireNotNull(CommercialPublicAgenda.create(listOf(
            PersonalReaderCase("SYNTHETIC", "Суд", "Инстанция", raw)
        )))
        return agenda.select(CommercialAgendaPeriod.CASES, LocalDate.of(2026, 12, 31))
            .rows.single()
    }

    @Test fun explicitMidnightRemainsKnownAndTimezoneIsNotInferred() {
        val value = row("2026-12-31 00:00")
        assertEquals(LocalDate.of(2026, 12, 31), value.hearingDate)
        assertEquals(LocalTime.MIDNIGHT, value.hearingTime)
        assertEquals(CommercialAgendaClock.PROVIDED, value.clock)
        assertEquals("31.12.2026, 00:00 · время из снимка, часовой пояс не указан",
            CommercialPublicAgenda.hearingLabel(value))
    }

    @Test fun existingDotDateAndOneDigitHourRetainCivilClock() {
        val value = row("31.12.2026 9:05")
        assertEquals(LocalTime.of(9, 5), value.hearingTime)
        assertEquals("31.12.2026, 09:05 · время из снимка, часовой пояс не указан",
            CommercialPublicAgenda.hearingLabel(value))
    }

    @Test fun dateOnlyDoesNotBecomeMidnightOrKnownClock() {
        val value = row("2026-12-31")
        assertEquals(CommercialAgendaClock.NOT_PROVIDED, value.clock)
        assertNull(value.hearingTime)
        assertEquals("31.12.2026, время не указано", CommercialPublicAgenda.hearingLabel(value))
    }

    @Test fun malformedClockKeepsKnownDateButDoesNotGuessTime() {
        val value = row("2026-12-31 25:61")
        assertEquals(LocalDate.of(2026, 12, 31), value.hearingDate)
        assertEquals(CommercialAgendaClock.UNCONFIRMED, value.clock)
        assertNull(value.hearingTime)
        assertEquals("31.12.2026, время не подтверждено", CommercialPublicAgenda.hearingLabel(value))
    }

    @Test fun missingAndUnrecognizedDatesRemainDistinct() {
        val missing = row("")
        val malformed = row("2026-02-31")
        assertNull(missing.hearingDate)
        assertNull(malformed.hearingDate)
        assertFalse(missing.dateUnrecognized)
        assertTrue(malformed.dateUnrecognized)
        assertEquals("дата заседания в снимке не указана", CommercialPublicAgenda.hearingLabel(missing))
        assertEquals("дата заседания в снимке не распознана", CommercialPublicAgenda.hearingLabel(malformed))
    }

    @Test fun explicitOffsetIsNeverConvertedOrEchoedAsConfirmedTime() {
        val value = row("2026-12-31T12:15+03:00")
        assertEquals(LocalDate.of(2026, 12, 31), value.hearingDate)
        assertEquals(CommercialAgendaClock.UNCONFIRMED, value.clock)
        assertNull(value.hearingTime)
        assertEquals("31.12.2026, время не подтверждено", CommercialPublicAgenda.hearingLabel(value))
    }
}
