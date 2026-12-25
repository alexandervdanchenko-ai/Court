package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class PersonalLanRecoveryTest {
    private val binding="authenticated-binding"
    private val now=1_800_000_000L
    private val elapsed=10_000L
    private fun access(at:Long=now,until:Long=now+7200)=PersonalReaderAccess(at,until,minOf(at+60,until))
    private fun delay(policy:PersonalLanRecovery,at:Long=now,clock:Long=elapsed,
                      kind:PersonalReadKind=PersonalReadKind.UNAVAILABLE,
                      diagnostic:PersonalReadDiagnostic=PersonalReadDiagnostic.LAN_SNAPSHOT_NETWORK,
                      requested:String=binding)=policy.nextDelay(requested,kind,diagnostic,at,clock)

    @Test fun noRetryUntilSuccessfulAuthenticatedSnapshot() {
        val p=PersonalLanRecovery()
        assertNull(delay(p))
        p.authenticated(null,access(),now,elapsed)
        assertNull(delay(p))
        p.authenticated(binding,PersonalReaderAccess(now,now+7200,now),now,elapsed)
        assertNull(delay(p))
    }

    @Test fun transientNetworkAndServerUnavailableBackOffAndResetOnRecovery() {
        val p=PersonalLanRecovery()
        p.authenticated(binding,access(),now,elapsed)
        assertEquals(5000L,delay(p))
        assertEquals(10000L,delay(p,diagnostic=PersonalReadDiagnostic.LAN_SNAPSHOT_TIMEOUT))
        assertEquals(20000L,delay(p,diagnostic=PersonalReadDiagnostic.LAN_SNAPSHOT_RESPONSE))
        assertEquals(45000L,delay(p))
        assertEquals(45000L,delay(p))
        // A live display lease is short, but retrying a stored authenticated
        // token within its owner grant is allowed without exposing old data.
        assertFalse(PersonalReaderDisplayPolicy.accessCurrent(access(),now+61))
        assertEquals(binding,p.currentBinding(now+61,elapsed+61_000))
        p.authenticated(binding,access(now+61),now+61,elapsed+61_000)
        assertEquals(5000L,delay(p,now+61,elapsed+61_000))
    }

    @Test fun explicitDenialTlsMalformedOrReplacementNeverRetries() {
        val p=PersonalLanRecovery()
        for((kind,diagnostic) in listOf(
            PersonalReadKind.ACCESS_DENIED to PersonalReadDiagnostic.LAN_SNAPSHOT_REJECTED,
            PersonalReadKind.UNAVAILABLE to PersonalReadDiagnostic.LAN_SNAPSHOT_TLS,
            PersonalReadKind.INVALID_RESPONSE to PersonalReadDiagnostic.LAN_SNAPSHOT_INVALID,
            PersonalReadKind.UNAVAILABLE to PersonalReadDiagnostic.LAN_PAIR_NETWORK,
            PersonalReadKind.ROLLBACK to PersonalReadDiagnostic.LAN_SNAPSHOT_INVALID)) {
            p.authenticated(binding,access(),now,elapsed)
            assertNull(delay(p,kind=kind,diagnostic=diagnostic))
            assertNull(p.currentBinding(now,elapsed))
        }
        p.authenticated(binding,access(),now,elapsed)
        assertNull(delay(p,requested="other-pc"))
        assertNull(p.currentBinding(now,elapsed))
    }

    @Test fun grantExpiryClockRollbackAndExplicitClearStopRecovery() {
        val p=PersonalLanRecovery()
        p.authenticated(binding,access(),now,elapsed)
        assertNull(p.currentBinding(now+7200,elapsed+7200000))
        p.authenticated(binding,access(),now,elapsed)
        assertNull(p.currentBinding(now+1,elapsed+7200000))
        p.authenticated(binding,access(),now,elapsed)
        assertNull(p.currentBinding(now-1,elapsed+1000))
        p.authenticated(binding,access(),now,elapsed)
        p.clear()
        assertNull(delay(p))
    }

    @Test fun authenticatedSameBindingCannotExtendGrantOrQueuePastIt() {
        val p=PersonalLanRecovery()
        p.authenticated(binding,access(until=now+100),now,elapsed)
        p.authenticated(binding,access(now+92,now+7200),now+92,elapsed+92000)
        assertEquals(5000L,delay(p,now+92,elapsed+92000))
        assertNull(delay(p,now+94,elapsed+94000))
        assertNull(p.currentBinding(now+94,elapsed+94000))
    }
}
