package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class IndependentMonitorContinuationPolicyTest {
    private val t0=1_798_000_000L
    private fun case(i:Int)=PersonalReaderCase("33-$i/2027","Synthetic court","Апелляция","",
        i.toString(16).padStart(64,'0'),"https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-"+i.toString(16).padStart(12,'0'))
    private val p=IndependentMonitorPolicy
    private val c=IndependentMonitorContinuationPolicy
    @Test fun `170 selected cases drain one ideal bounded round without dropping or duplicate claims`() {
        val cases=(1..170).map{case(it)}
        var state=p.configure(IndependentMonitorSchedule(),cases,true,true,t0,30)
        val round=c.start(t0,30);var now=t0;var passes=0;val seen=mutableSetOf<String>()
        while(now<round.expiresAt){
            var budget=IndependentMonitorBudget(now);passes++
            while(true){
                val step=p.claimNext(state,cases,budget,now);state=step.schedule;budget=step.budget
                when(val action=step.decision){
                    is IndependentMonitorDecision.Check->{
                        assertTrue(seen.add(action.claim.ref));state=p.finish(state,action.claim,PublicCourtStatus.VERIFIED,now+1);now++
                    }
                    is IndependentMonitorDecision.RetryAfter->{val delay=action.epochSeconds-now
                        if(delay in 1..5)now+=delay else break
                    }
                    else->break
                }
            }
            if(seen.size==cases.size)break
            val next=c.afterBudget(state,cases,round,now)!!
            assertTrue(next.notBefore>=now+60 && c.mayStart(state,next,next.notBefore))
            now=next.notBefore
        }
        assertEquals(170,seen.size);assertEquals(170,state.entries.size);assertEquals(15,passes)
        assertTrue(now<round.expiresAt)
        assertNull(c.afterBudget(state,cases,round,now))
    }
    @Test fun `stale serial disable changed identity and cancelled round cannot continue`() {
        val cases=listOf(case(1),case(2))
        var state=p.configure(IndependentMonitorSchedule(),cases,true,true,t0,30)
        val round=c.start(t0,30);val request=c.afterBudget(state,cases,round,t0)!!
        assertFalse(c.mayStart(state,request,t0+59))
        assertTrue(c.mayStart(state,request,t0+60))
        assertFalse(c.mayStart(state,request,round.expiresAt))
        val step=p.claimNext(state,cases,IndependentMonitorBudget(t0),t0)
        assertFalse(c.mayStart(step.schedule,request,t0+60));assertNull(c.afterBudget(step.schedule,cases,round,t0))
        state=p.finish(step.schedule,(step.decision as IndependentMonitorDecision.Check).claim,PublicCourtStatus.VERIFIED,t0+1)
        assertFalse(c.mayStart(state,request,t0+60))
        val disabled=p.configure(state,emptyList(),false,true,t0+2)
        assertNull(c.afterBudget(disabled,cases,round,t0+2))
        assertNull(c.afterBudget(state,listOf(cases[1].copy(number="99-1/2027")),round,t0+2))
    }
    @Test fun `host wait challenge and no future polling honor round boundary`() {
        val cases=listOf(case(1),case(2));val round=c.start(t0,15)
        val state=p.configure(IndependentMonitorSchedule(),cases,true,true,t0,15)
        val first=p.claimNext(state,cases,IndependentMonitorBudget(t0),t0)
        val claim=(first.decision as IndependentMonitorDecision.Check).claim
        val failed=p.finish(first.schedule,claim,PublicCourtStatus.UNAVAILABLE,t0+1)
        assertEquals(t0+61,c.afterBudget(failed,cases,round,t0+1)!!.notBefore)
        val challenged=p.finish(first.schedule,claim,PublicCourtStatus.MANUAL_REQUIRED,t0+1)
        assertNull(c.afterBudget(challenged,cases,round,t0+1))
        assertNull(c.afterBudget(failed,cases,round,round.expiresAt-30))
        assertNull(c.afterBudget(state,cases,round,round.expiresAt))
        assertFalse(c.valid(round,t0-1,15));assertFalse(c.valid(round,t0,30))
    }
    @Test fun `progress counts only selected current identities and verified facts`() {
        val cases=listOf(case(1),case(2));val id="00000000-0000-0000-0000-000000000001"
        var record=IndependentMonitorRecord.create(id).configure(cases,true,true,30,t0)
        val (claimed,step)=record.claim(cases,IndependentMonitorBudget(t0),t0)
        val action=step.decision as IndependentMonitorDecision.Check
        val obs=PublicCourtObservation(action.claim.ref,action.case.publicUrl!!,null,"Synthetic","",null,t0,emptyList())
        record=claimed.complete(action.claim,action.case,PublicCourtResult(PublicCourtStatus.VERIFIED,obs),t0+1)
        val progress=c.progress(record,cases,t0+1)
        assertEquals(2,progress.selected);assertEquals(1,progress.confirmed);assertEquals(1,progress.due)
        assertEquals(t0,progress.latestConfirmed);assertEquals(t0,progress.oldestConfirmed)
        assertEquals(1,c.progress(record,listOf(cases[1]),t0+1).selected)
    }
}
