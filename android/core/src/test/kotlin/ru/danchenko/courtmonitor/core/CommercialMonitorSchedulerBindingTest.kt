package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Consent
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.CurrentAuthority
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.JobSpec
import ru.danchenko.courtmonitor.core.CommercialMonitorSchedulerBinding.State

class CommercialMonitorSchedulerBindingTest {
    private val now = 1_800_000_000L
    private val scope = "a".repeat(64)
    private val authority = CurrentAuthority(scope, now+60, true)
    private val consent = Consent(scope, 1, true, 15, 2)
    private class Fake : CommercialMonitorSchedulerPort {
        var pending:CommercialPendingMonitorJob = CommercialPendingMonitorJob.Missing
        var adds=0; var cancels=0; var accept=true; var mutate=true
        override fun inspect()=pending
        override fun replaceOwned(spec: JobSpec):Boolean {
            adds++
            if (accept && mutate) pending=CommercialPendingMonitorJob.Owned(spec.ticket)
            return accept
        }
        override fun cancelOwned():Boolean {
            cancels++
            if (accept && mutate) pending=CommercialPendingMonitorJob.Missing
            return accept
        }
    }

    @Test fun noAuthorityNeverCallsEnqueue() {
        val p=Fake()
        val binding=CommercialMonitorSchedulerBinding(p)
        assertEquals(State.NOT_SCHEDULED,binding.reconcile(null,consent,now))
        assertEquals(State.NOT_SCHEDULED,binding.reconcile(authority,null,now))
        assertEquals(0,p.adds)
    }

    @Test fun matchingReadbackAndGenerationChange() {
        val p=Fake()
        val binding=CommercialMonitorSchedulerBinding(p)
        assertEquals(State.PENDING,binding.reconcile(authority,consent,now))
        assertEquals(State.PENDING,binding.reconcile(authority,consent,now))
        assertEquals(1,p.adds)
        assertEquals(State.PENDING,binding.reconcile(authority,consent.copy(generation=2),now))
        assertEquals(2,p.adds)
        assertEquals(2L,(p.pending as CommercialPendingMonitorJob.Owned).ticket.generation)
    }

    @Test fun cancelOnLogoutOptOutExpiryAndMalformedOwnedRecord() {
        for(mode in 0..3) {
            val p=Fake()
            val binding=CommercialMonitorSchedulerBinding(p)
            if(mode==3) p.pending=CommercialPendingMonitorJob.OwnedMalformed
            else assertEquals(State.PENDING,binding.reconcile(authority,consent,now))
            val result=when(mode){
                0->binding.reconcile(null,consent,now)
                1->binding.reconcile(authority,consent.copy(enabled=false),now)
                2->binding.reconcile(authority,consent,authority.validUntil)
                else->binding.reconcile(null,null,now)
            }
            assertEquals(State.NOT_SCHEDULED,result);assertEquals(1,p.cancels)
        }
    }

    @Test fun collisionIsNeverOverwrittenOrCancelled() {
        val p=Fake().apply{pending=CommercialPendingMonitorJob.Foreign}
        val binding=CommercialMonitorSchedulerBinding(p)
        assertEquals(State.FOREIGN_CONFLICT,binding.reconcile(authority,consent,now))
        assertEquals(State.FOREIGN_CONFLICT,binding.reconcile(null,null,now))
        assertEquals(0,p.adds);assertEquals(0,p.cancels)
    }

    @Test fun osFailureAndFalsePositiveReadbackNeverPublishPending() {
        val p=Fake().apply{accept=false}
        val binding=CommercialMonitorSchedulerBinding(p)
        assertEquals(State.FAILED,binding.reconcile(authority,consent,now))
        p.accept=true;p.mutate=false
        assertEquals(State.FAILED,binding.reconcile(authority,consent,now))
        p.pending=CommercialPendingMonitorJob.Unavailable
        assertEquals(State.FAILED,binding.reconcile(authority,consent,now))
        p.pending=CommercialPendingMonitorJob.OwnedMalformed
        assertEquals(State.FAILED,binding.reconcile(null,null,now))
    }
}
