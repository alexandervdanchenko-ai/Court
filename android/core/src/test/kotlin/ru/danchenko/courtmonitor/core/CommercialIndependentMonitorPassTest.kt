package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Consent
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Constraints
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.CurrentAuthority
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.JobTicket
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorPass.End

class CommercialIndependentMonitorPassTest {
    private val now=1_800_000_000L
    private val id="00000000-0000-4000-8000-000000000001"
    private val binding="a".repeat(64)
    private val ref="b".repeat(64)
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001"
    private val case=PersonalReaderCase("33-111/2027","Синтетический городской суд","Апелляция","",ref,url,null)
    private val ticket=JobTicket(binding,1,15)
    private val snapshot=CommercialMonitorPassSnapshot(CurrentAuthority(binding,now+3600,true),
        Consent(binding,1,true,15,1), Constraints(true,true,true,true), id,
        IndependentMonitorRecord.create(id).configure(listOf(case),true,true,15,now),listOf(case))
    private fun observed(at:Long)=PublicCourtObservation(ref,url,null,"SYN_STATUS","","2027-01-15 10:00",at,emptyList())
    private class Store(var state:CommercialMonitorPassSnapshot?):CommercialMonitorPassStore,CommercialMonitorPassTransaction {
        var saves=0
        var admitWrite=true
        var beforeWrite: (()->Unit)?=null
        override fun <T> transaction(action:CommercialMonitorPassTransaction.()->T):T=action(this)
        override fun current()=state
        override fun save(expected:IndependentMonitorRecord,updated:IndependentMonitorRecord,stillCurrent:()->Boolean):Boolean {
            beforeWrite?.invoke()
            if(!admitWrite || !stillCurrent() || state?.record!=expected)return false
            state=state!!.copy(record=updated);saves++;return true
        }
    }

    @Test fun noAuthorityWrongRegistryOrUnselectedCasesNoIoOrWrite(){
        val wrongId="00000000-0000-4000-8000-000000000002"
        val invalid=listOf(null, snapshot.copy(registryId=wrongId),
            snapshot.copy(consent=snapshot.consent.copy(enabled=false)),
            snapshot.copy(publicCandidates=listOf(case.copy(number="33-999/2027"))),
            snapshot.copy(publicCandidates=listOf(case,case)),
            snapshot.copy(authority=snapshot.authority.copy(validUntil=now)))
        for(s in invalid){
            val store=Store(s)
            val runner=CommercialIndependentMonitorPass(store,{_,_,_->fail("I/O");error("I/O")},{now})
            assertEquals(End.BLOCKED,runner.run(ticket){false});assertEquals(0,store.saves)
        }
    }

    @Test fun durableClaimBeforeOneSyntheticCheckAndAtomicVerifiedResult(){
        var stamp=now
        var calls=0
        val store=Store(snapshot)
        val runner=CommercialIndependentMonitorPass(store,{candidate,previous,started->
            assertEquals(1,store.saves);assertNotNull(store.state!!.record.schedule.active)
            assertEquals(case,candidate);assertNull(previous);assertEquals(now,started)
            calls++;stamp++
            PublicCourtResult(PublicCourtStatus.VERIFIED,observed(now))
        },{stamp},{stamp+=it})
        assertEquals(End.DEFERRED,runner.run(ticket){false})
        assertEquals(1,calls);assertEquals(2,store.saves)
        assertEquals(observed(now),store.state!!.record.previous(case))
        assertNull(store.state!!.record.schedule.active)
    }

    @Test fun cancelLogoutExpiryOrGenerationChangeDuringIoNoResultCommit(){
        for(mode in 0..3) {
            var stamp=now
            var cancelled=false
            val store=Store(snapshot)
            val runner=CommercialIndependentMonitorPass(store,{_,_,_->
                when(mode){
                    0->cancelled=true
                    1->store.state=null
                    2->stamp=snapshot.authority.validUntil
                    else->store.state=store.state!!.copy(consent=snapshot.consent.copy(generation=2))
                }
                PublicCourtResult(PublicCourtStatus.VERIFIED,observed(now))
            },{stamp})
            assertEquals(End.CANCELLED,runner.run(ticket){cancelled})
            assertEquals(1,store.saves);assertNull(store.state?.record?.previous(case))
        }
    }

    @Test fun failedClaimWriteAndCancelledWriteAdmissionNeverRequests(){
        var cancelled=false
        val store=Store(snapshot).apply{admitWrite=false}
        val runner=CommercialIndependentMonitorPass(store,{_,_,_->fail("I/O");error("I/O")},{now})
        assertEquals(End.FAILED,runner.run(ticket){cancelled})
        store.admitWrite=true;store.beforeWrite={cancelled=true}
        assertEquals(End.FAILED,runner.run(ticket){cancelled});assertEquals(0,store.saves)
    }

    @Test fun cancellationOrRevocationAtAtomicWriteBoundaryDropsResult(){
        for(mode in 0..1) {
            var cancelled=false
            val store=Store(snapshot)
            store.beforeWrite={
                if(store.saves==1) {
                    if(mode==0)cancelled=true
                    else store.state=store.state!!.copy(consent=snapshot.consent.copy(generation=2))
                }
            }
            val runner=CommercialIndependentMonitorPass(store,{_,_,_->
                PublicCourtResult(PublicCourtStatus.VERIFIED,observed(now))
            },{now})
            assertEquals(End.CANCELLED,runner.run(ticket){cancelled})
            assertEquals(1,store.saves);assertNull(store.state!!.record.previous(case))
        }
    }

    @Test fun manualRequiredPausesHostAndDoesNotInventObservation(){
        val store=Store(snapshot)
        var calls=0
        val runner=CommercialIndependentMonitorPass(store,{_,_,_->calls++;
            PublicCourtResult(PublicCourtStatus.MANUAL_REQUIRED,null)
        },{now})
        assertEquals(End.NO_WORK,runner.run(ticket){false})
        assertEquals(1,calls);assertEquals("MANUAL_REQUIRED",store.state!!.record.finding(case)!!.lastError)
        assertEquals(End.NO_WORK,runner.run(ticket){false});assertEquals(1,calls)
        assertNull(store.state!!.record.previous(case))
    }
}
