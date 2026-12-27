package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Action
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Consent
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Constraints
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Coverage
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.CurrentAuthority

class CommercialIndependentMonitorGateTest {
    private val now = 1_800_000_000L
    private val binding = "a".repeat(64)
    private val authority = CurrentAuthority(binding, now + 3600, true)
    private val consent = Consent(binding, 1, true, 15, 2)
    private val ready = Constraints(true, true, true, true)
    private val ticket get() = requireNotNull(CommercialIndependentMonitorGate.desired(authority, consent, now)).ticket

    @Test fun noAuthorityOrExplicitOptInNeverEnqueues() {
        assertEquals(Action.NONE, CommercialIndependentMonitorGate.reconcile(null, consent, null, now).action)
        assertEquals(Action.NONE, CommercialIndependentMonitorGate.reconcile(authority, null, null, now).action)
        assertEquals(Action.NONE, CommercialIndependentMonitorGate.reconcile(authority.copy(publicRegistryReady=false), consent, null, now).action)
        assertEquals(Action.NONE, CommercialIndependentMonitorGate.reconcile(authority, consent.copy(enabled=false), null, now).action)
    }

    @Test fun enforceIntervalAndManualOnlySelection() {
        for (interval in listOf(14, 1441, Int.MAX_VALUE)) {
            assertNull(CommercialIndependentMonitorGate.desired(authority, consent.copy(intervalMinutes=interval), now))
        }
        assertNull(CommercialIndependentMonitorGate.desired(authority, consent.copy(selectedSupportedCount=0), now))
        val spec = requireNotNull(CommercialIndependentMonitorGate.desired(authority, consent.copy(intervalMinutes=1440), now))
        assertEquals(86_400_000L,spec.intervalMillis)
        assertTrue(spec.networkConnected && spec.batteryNotLow && spec.storageNotLow)
        assertFalse(spec.persisted)
        assertEquals(30_000L,spec.exponentialBackoffMillis)
        assertEquals(0x434d41,spec.jobId)
    }

    @Test fun oneTicketAndChangedGenerationRequireReplacement() {
        val first = CommercialIndependentMonitorGate.reconcile(authority, consent, null, now)
        assertEquals(Action.REPLACE_UNIQUE,first.action)
        assertEquals(Action.KEEP,CommercialIndependentMonitorGate.reconcile(authority, consent, ticket, now).action)
        val later = CommercialIndependentMonitorGate.reconcile(authority, consent.copy(generation=2), ticket, now)
        assertEquals(Action.REPLACE_UNIQUE,later.action)
        assertNotEquals(ticket,later.desired!!.ticket)
    }

    @Test fun recheckLogoutRevocationAndExpiryBeforeIoAndCommit() {
        val changed = authority.copy(binding="b".repeat(64))
        assertTrue(CommercialIndependentMonitorGate.canProceed(authority,consent,ticket,ready,false,now))
        assertFalse(CommercialIndependentMonitorGate.canProceed(changed,consent,ticket,ready,false,now))
        assertFalse(CommercialIndependentMonitorGate.canProceed(authority,consent.copy(generation=2),ticket,ready,false,now))
        assertFalse(CommercialIndependentMonitorGate.canProceed(authority,consent.copy(enabled=false),ticket,ready,false,now))
        assertFalse(CommercialIndependentMonitorGate.canProceed(null,consent,ticket,ready,false,now))
        assertFalse(CommercialIndependentMonitorGate.canProceed(authority,consent,ticket,ready,false,authority.validUntil))
        assertEquals(Action.CANCEL,CommercialIndependentMonitorGate.reconcile(null,consent,ticket,now).action)
        assertEquals(Action.CANCEL,CommercialIndependentMonitorGate.reconcile(authority,consent.copy(enabled=false),ticket,now).action)
    }

    @Test fun stopAndOsConstraintsNeverPermitRequestOrPublish() {
        assertFalse(CommercialIndependentMonitorGate.canProceed(authority,consent,ticket,ready,true,now))
        for (c in listOf(ready.copy(userUnlocked=false),ready.copy(networkConnected=false),
            ready.copy(batteryNotLow=false),ready.copy(storageNotLow=false))) {
            assertFalse(CommercialIndependentMonitorGate.canProceed(authority,consent,ticket,c,false,now))
        }
    }

    @Test fun staleIsBasedOnActualVerificationNotJobStatus() {
        fun state(time:Long?,online:Boolean,scope:String?=binding,a:CurrentAuthority?=authority,generation:Long?=1) =
            CommercialIndependentMonitorGate.coverage(a,consent,scope,generation,time,online,now)
        assertEquals(Coverage.NO_CONFIRMED_RESULT,state(null,true))
        assertEquals(Coverage.NO_CONFIRMED_RESULT,state(now+1,true))
        assertEquals(Coverage.NO_CONFIRMED_RESULT,state(now,true,"c".repeat(64)))
        assertEquals(Coverage.NO_CONFIRMED_RESULT,state(now,true,a=null))
        assertEquals(Coverage.NO_CONFIRMED_RESULT,state(now,true,generation=2))
        assertEquals(Coverage.VERIFIED_AT,state(now,true))
        assertEquals(Coverage.STALE,state(now,false))
        assertEquals(Coverage.STALE,state(now-900,true))
    }
}
