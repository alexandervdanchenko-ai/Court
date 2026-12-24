package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class IndependentMonitorPolicyTest {
    private val now=1_800_000_000L
    private fun c(i:Int)=PersonalReaderCase("33-${100+i}/2027","Синтетический городской суд","Апелляция","",
        caseRef=i.toString(16).padStart(64,'0'),publicUrl="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-${i.toString(16).padStart(12,'0')}")
    private fun start(cases:List<PersonalReaderCase>,interval:Int=15)=IndependentMonitorPolicy.configure(IndependentMonitorSchedule(),cases,true,true,now,interval)
    private fun step(s:IndependentMonitorSchedule,cases:List<PersonalReaderCase>,time:Long=now,b:IndependentMonitorBudget=IndependentMonitorBudget(now))=
        IndependentMonitorPolicy.claimNext(s,cases,b,time)
    private fun claim(s:IndependentMonitorStep)=(s.decision as IndependentMonitorDecision.Check)
    private fun rejects(f:()->Unit){try{f();fail("expected rejection")}catch(_:IllegalArgumentException){}}
    @Test fun offByDefaultExplicitScopeAndUnsupportedNeverSelected(){
        val cases=listOf(c(1),c(2))
        assertEquals(IndependentMonitorDecision.Disabled,step(IndependentMonitorSchedule(),cases).decision)
        rejects{IndependentMonitorPolicy.configure(IndependentMonitorSchedule(),cases,true,false,now)}
        rejects{start(listOf(c(1).copy(publicUrl="https://kad.arbitr.ru/Card/00000000-0000-4000-8000-000000000001")))}
        rejects{start(listOf(c(1),c(1)))}
        val selected=start(listOf(c(1)))
        assertEquals(c(1).caseRef,claim(step(selected,cases)).claim.ref)
        assertEquals(IndependentMonitorDecision.NoEligibleCases,step(selected,listOf(c(2))).decision)
        assertEquals(IndependentMonitorDecision.NoEligibleCases,step(selected,listOf(c(1).copy(number="33-999/2027"))).decision)
        assertEquals(IndependentMonitorDecision.NoEligibleCases,step(selected,listOf(c(1),c(1))).decision)
    }
    @Test fun largeRegistryPassLimitIsFairAndDoesNotDropCases(){
        val cases=(1..501).map(::c)
        var s=start(cases);assertEquals(501,s.entries.size)
        var b=IndependentMonitorBudget(now)
        var time=now;val checked=mutableSetOf<String>()
        repeat(IndependentMonitorPolicy.MAX_PER_PASS){
            val q=step(s,cases,time,b);val a=claim(q)
            assertTrue(checked.add(a.claim.ref));b=q.budget
            s=IndependentMonitorPolicy.finish(q.schedule,a.claim,PublicCourtStatus.VERIFIED,time+1)
            time+=5
        }
        assertEquals(IndependentMonitorDecision.EndPass,step(s,cases,time,b).decision)
        assertEquals(501,s.entries.size)
        val next=claim(step(s,cases,time,IndependentMonitorBudget(time)))
        assertFalse(next.claim.ref in checked)
    }
    @Test fun oneInFlightHostPacingAndExpiredClaimRecovery(){
        val cases=listOf(c(1),c(2))
        val one=step(start(cases),cases)
        val a=claim(one).claim
        assertEquals(IndependentMonitorDecision.RetryAfter(a.expiresAt),step(one.schedule,cases,now+1,one.budget).decision)
        val done=IndependentMonitorPolicy.finish(one.schedule,a,PublicCourtStatus.VERIFIED,now+1)
        assertEquals(IndependentMonitorDecision.RetryAfter(now+4),step(done,cases,now+2,one.budget).decision)
        val two=step(done,cases,now+4,one.budget);assertNotEquals(a.ref,claim(two).claim.ref)
        val expired=step(two.schedule,cases,now+65,two.budget)
        assertEquals(now+65+900L,expired.schedule.entries[claim(two).claim.ref]!!.dueAt)
        assertNull(expired.schedule.active)
        assertTrue(expired.decision is IndependentMonitorDecision.RetryAfter)
        rejects{IndependentMonitorPolicy.finish(expired.schedule,claim(two).claim,PublicCourtStatus.UNCHANGED,now+66)}
    }
    @Test fun backoffPreservesSelectionAndSuccessRestoresConfiguredCadence(){
        val cases=listOf(c(1))
        val a=step(start(cases,30),cases)
        val f=IndependentMonitorPolicy.finish(a.schedule,claim(a).claim,PublicCourtStatus.PARTIAL,now+1)
        assertEquals(now+1801,f.entries[c(1).caseRef]!!.dueAt)
        assertEquals(IndependentMonitorDecision.RetryAfter(now+1801),step(f,cases,now+2,a.budget).decision)
        val t=now+1801
        val b=step(f,cases,t,IndependentMonitorBudget(t))
        val g=IndependentMonitorPolicy.finish(b.schedule,claim(b).claim,PublicCourtStatus.UNAVAILABLE,t+1)
        assertEquals(t+3601,g.entries[c(1).caseRef]!!.dueAt)
        val u=t+3601
        val n=step(g,cases,u,IndependentMonitorBudget(u))
        val success=IndependentMonitorPolicy.finish(n.schedule,claim(n).claim,PublicCourtStatus.UNCHANGED,u+1)
        assertEquals(0,success.entries[c(1).caseRef]!!.failures)
        assertEquals(u+1801,success.entries[c(1).caseRef]!!.dueAt)
        assertEquals(30,success.intervalMinutes)
    }
    @Test fun challengePausesSourceUntilExplicitHumanResumeAndSurvivesReconfiguration(){
        val cases=listOf(c(1),c(2))
        val a=step(start(cases),cases)
        val blocked=IndependentMonitorPolicy.finish(a.schedule,claim(a).claim,PublicCourtStatus.MANUAL_REQUIRED,now+1)
        val pausedAt=now+3600
        assertEquals(IndependentMonitorDecision.NoEligibleCases,step(blocked,cases,pausedAt,IndependentMonitorBudget(pausedAt)).decision)
        val empty=IndependentMonitorPolicy.configure(blocked,emptyList(),true,true,pausedAt)
        val reselected=IndependentMonitorPolicy.configure(empty,cases,true,true,pausedAt)
        assertEquals(IndependentMonitorDecision.NoEligibleCases,step(reselected,cases,pausedAt,IndependentMonitorBudget(pausedAt)).decision)
        rejects{IndependentMonitorPolicy.resume(reselected,requireNotNull(c(1).caseRef),false,pausedAt)}
        val resumed=IndependentMonitorPolicy.resume(reselected,requireNotNull(c(1).caseRef),true,pausedAt)
        assertTrue(step(resumed,cases,pausedAt,IndependentMonitorBudget(pausedAt)).decision is IndependentMonitorDecision.Check)
    }
    @Test fun disablingInvalidatesLateResultAndElapsedPassEnds(){
        val cases=listOf(c(1))
        val a=step(start(cases),cases)
        val disabled=IndependentMonitorPolicy.configure(a.schedule,cases,false,true,now+1)
        assertEquals(IndependentMonitorDecision.Disabled,step(disabled,cases,now+2).decision)
        rejects{IndependentMonitorPolicy.finish(disabled,claim(a).claim,PublicCourtStatus.VERIFIED,now+2)}
        val later=now+IndependentMonitorPolicy.MAX_PASS_SECONDS
        assertEquals(IndependentMonitorDecision.EndPass,step(start(cases),cases,later).decision)
    }
    @Test fun selectedDetailMetadataNeverGoesIntoAutonomousRequest(){
        val x=c(1).copy(details=PersonalCaseDetails("hearing","2027-01-15","10:00","SYN_ROOM",listOf("SYN_P"),listOf("SYN_D"),true))
        val s=start(listOf(x))
        val q=claim(step(s,listOf(x)))
        assertNull(q.case.details)
        assertFalse(q.toString().contains("SYN_P"))
        assertFalse(s.toString().contains("SYN_P"))
    }
}
