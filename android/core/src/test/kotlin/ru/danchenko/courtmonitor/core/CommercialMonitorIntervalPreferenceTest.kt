package ru.danchenko.courtmonitor.core
import org.junit.Assert.*
import org.junit.Test

class CommercialMonitorIntervalPreferenceTest {
    @Test fun exactBoundedWholeMinutes() {
        for (v in listOf(15,30,60,1440)) assertEquals(v,CommercialMonitorIntervalPreference.parse(v.toString()))
        assertEquals(30,CommercialMonitorIntervalPreference.parse(" 30 "))
        for (v in listOf("", "14", "1441", "-15", "15.5", "1e2", "9999999", "١٥"))
            assertNull(CommercialMonitorIntervalPreference.parse(v))
    }
    @Test fun persistedInvalidNumberDoesNotBecomeDefaultOrConsent() {
        for (v in listOf(-1,0,14,1441,Int.MAX_VALUE)) assertFalse(CommercialMonitorIntervalPreference.isValid(v))
        assertTrue(CommercialMonitorIntervalPreference.isValid(15))
    }
}
