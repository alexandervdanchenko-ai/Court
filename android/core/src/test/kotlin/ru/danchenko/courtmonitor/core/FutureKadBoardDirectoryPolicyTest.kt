package ru.danchenko.courtmonitor.core

import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import org.junit.Assert.*
import org.junit.Test

class FutureKadBoardDirectoryPolicyTest {
    private val now=Instant.parse("2026-12-24T21:15:00Z") // 25 Dec in Moscow
    private val row=FutureKadAppointment("a".repeat(64),"А40-123/2026",
        "https://kad.arbitr.ru/Card/00000000-0000-4000-8000-000000000001", "b".repeat(32),"SYN_PROCEEDING",
        "Арбитражный суд города Москвы","Зал № 3037",LocalDate.parse("2026-12-25"),LocalTime.of(9,30),KadAppointmentStatus.OPEN)
    private fun link(r:FutureKadAppointment?,current:FutureKadAppointment?=r,live:Boolean=true)=
        FutureKadBoardDirectoryPolicy.directoryLink(r,current,live,now)
    @Test fun exactLiveRowUsesOnlyFixedOfficialDirectory() {
        assertEquals("https://msk.arbitr.ru/node/15971",link(row))
        assertEquals(link(row),link(row.copy(room="Зал судебного заседания № 11071")))
        assertFalse(link(row)!!.contains(row.caseNumber));assertFalse(link(row)!!.contains(row.eventKey))
    }
    @Test fun offlineMissingOrChangedEvidenceNeverOffersLink() {
        assertNull(link(row,live=false));assertNull(link(row,null));assertNull(link(null))
        for(changed in listOf(row.copy(eventKey="c".repeat(32)),row.copy(proceedingId="OTHER"),row.copy(room="3057"),
            row.copy(time=LocalTime.of(10,30)),row.copy(status=KadAppointmentStatus.REMOVED),row.copy(caseRef="c".repeat(64))))assertNull(link(row,changed))
    }
    @Test fun sourceCourtRoomDateStatusTimeAndIdentityAreFailClosed() {
        for(bad in listOf(row.copy(cardUrl="https://evil.invalid/Card/00000000-0000-4000-8000-000000000001"),
            row.copy(cardUrl=row.cardUrl+"?caseNumber=secret"),row.copy(court="Арбитражный суд Московской области"),
            row.copy(room="зал 1234"),row.copy(room="Зал №3037 / 3057"),row.copy(room=""),row.copy(day=row.day.minusDays(1)),
            row.copy(time=null),row.copy(time=LocalTime.of(9,30,1)),row.copy(status=KadAppointmentStatus.UNKNOWN),
            row.copy(status=KadAppointmentStatus.CANCELLED),row.copy(eventKey=""),row.copy(proceedingId="bad id"),
            row.copy(caseRef=""),row.copy(caseNumber="SYN_CASE")))assertNull(link(bad))
    }
}
