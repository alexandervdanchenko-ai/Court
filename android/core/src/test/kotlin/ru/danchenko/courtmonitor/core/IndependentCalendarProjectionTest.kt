package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class IndependentCalendarProjectionTest {
    private val now=1_800_000_000L
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001"
    private val fields=LocalCaseFields("33-111/2027","Синтетический городской суд","Апелляция",url)
    private fun registry()=LocalCaseRegistry.create().addManual(fields,now=now)
    private fun result(registry:LocalCaseRegistry,hearing:String?,events:List<PublicCourtEvent>):IndependentMonitorRecord {
        val case=registry.monitorCandidate(registry.active().single().id)!!
        val selected=IndependentMonitorRecord.create(registry.registryId).configure(listOf(case),true,true,15,now)
        val (claimed,step)=selected.claim(listOf(case),IndependentMonitorBudget(now),now)
        val claim=(step.decision as IndependentMonitorDecision.Check).claim
        val observation=PublicCourtObservation(case.caseRef!!,url,null,"SYN","",hearing,now,events)
        return claimed.complete(claim,case,PublicCourtResult(PublicCourtStatus.VERIFIED,observation),now+1)
    }
    @Test fun trueSourceDateTimeTypeAndRoomWithoutInventedParties(){
        val r=registry()
        val obs=result(r,"2027-01-15 00:00",listOf(PublicCourtEvent("2027-01-15","00:00","Предварительное судебное заседание","","зал 101","preliminary")))
        val entry=IndependentCalendarProjection.project(r,obs).single()
        assertEquals(now,entry.checkedAt);assertEquals("2027-01-15 00:00",entry.case.nextHearing)
        val d=entry.case.details!!
        assertEquals("preliminary",d.hearingType);assertEquals("00:00",d.hearingTime);assertEquals("зал 101",d.room)
        assertTrue(d.plaintiffs.isEmpty());assertTrue(d.defendants.isEmpty());assertFalse(d.participantsComplete)
        val disabled=obs.configure(emptyList(),false,true,15,now+2)
        assertEquals(listOf(entry),IndependentCalendarProjection.project(r,disabled))
        val row=r.active().single()
        assertTrue(IndependentCalendarProjection.project(r.archive(row.id,row.revision,true,now+3),obs).isEmpty())
        assertTrue(IndependentCalendarProjection.project(registry(),obs).isEmpty())
        assertTrue(IndependentCalendarProjection.project(r.editManualFields(row.id,row.revision,fields.copy(number="33-222/2027"),true,now+3),obs).isEmpty())
    }
    @Test fun cancelledMissingAndAmbiguousHearingNotInvented(){
        val r=registry()
        assertTrue(IndependentCalendarProjection.project(r,result(r,null,emptyList())).isEmpty())
        val entry=IndependentCalendarProjection.project(r,result(r,"2027-01-16",listOf(
            PublicCourtEvent("2027-01-16",null,"Беседа","","зал A","conversation"),
            PublicCourtEvent("2027-01-16",null,"Судебное заседание","","зал B","hearing")))).single()
        assertNull(entry.case.details!!.hearingTime);assertEquals("unknown",entry.case.details!!.hearingType)
        assertEquals("",entry.case.details!!.room)
        assertTrue(IndependentCalendarProjection.samePublicCase(entry.case,entry.case.copy(publicUrl=url.replace("www.",""))))
        assertFalse(IndependentCalendarProjection.samePublicCase(entry.case,entry.case.copy(publicUrl=url.replace("000000000001","000000000002"))))
    }

    @Test fun onlyExactKnownCaseAndHearingFactsSuppressCrossSourceDuplicate(){
        val r=registry()
        val entry=IndependentCalendarProjection.project(r,result(r,"2027-01-15 09:30",listOf(
            PublicCourtEvent("2027-01-15","09:30","Предварительное судебное заседание","","Зал 101","preliminary")))).single().case
        val details=entry.details!!
        val pc=entry.copy(caseRef="b".repeat(64),details=details.copy(plaintiffs=listOf("SYN_P"),defendants=listOf("SYN_D")))
        assertTrue(IndependentCalendarProjection.sameConfirmedHearing(pc,entry))
        assertTrue(IndependentCalendarProjection.sameConfirmedHearing(pc.copy(publicUrl=url.replace("www.","")),entry))
        for(other in listOf(pc.copy(details=null),pc.copy(number="33-222/2027"),pc.copy(courtName="Other court"),
            pc.copy(instance="Other instance"),pc.copy(uid="77RS0001-01-2027-000001-01"),
            pc.copy(details=details.copy(hearingType="hearing")),pc.copy(details=details.copy(room="Зал 102")),
            pc.copy(details=details.copy(room="")),pc.copy(details=details.copy(hearingTime=null)),
            pc.copy(details=details.copy(hearingDate="2027-01-16"))))assertFalse(IndependentCalendarProjection.sameConfirmedHearing(other,entry))
        val unknown=pc.copy(details=details.copy(hearingType="unknown"))
        val dateOnly=pc.copy(details=details.copy(hearingTime=null))
        assertFalse(IndependentCalendarProjection.sameConfirmedHearing(unknown,unknown))
        assertFalse(IndependentCalendarProjection.sameConfirmedHearing(dateOnly,dateOnly))
    }

    @Test fun failedNewAttemptPreservesLastKnownButRevokesCalendarHandoff(){
        val r=registry()
        val good=result(r,"2027-01-15 09:30",listOf(PublicCourtEvent("2027-01-15","09:30","Судебное заседание","","Зал 101","hearing")))
        val before=IndependentCalendarProjection.project(r,good).single()
        assertTrue(before.latestAttemptVerified)
        val candidate=r.monitorCandidate(r.active().single().id)!!
        val t=now+1000
        val (claimed,step)=good.claim(listOf(candidate),IndependentMonitorBudget(t),t)
        val failed=claimed.complete((step.decision as IndependentMonitorDecision.Check).claim,candidate,
            PublicCourtResult(PublicCourtStatus.PARTIAL,good.previous(candidate)),t+1)
        val after=IndependentCalendarProjection.project(r,failed).single()
        assertEquals(before.case,after.case);assertEquals(before.checkedAt,after.checkedAt)
        assertEquals(t+1,after.lastAttempt);assertEquals("PARTIAL",after.lastError)
        assertFalse(after.latestAttemptVerified)
        assertFalse(NativeCalendarHandoff.currentIndependent(before,listOf(after)))
        assertFalse(NativeCalendarHandoff.currentIndependent(after,listOf(after)))
    }

    @Test fun pendingAndAbandonedLeaseNeverAuthorizeOlderCalendarHandoff(){
        val r=registry()
        val good=result(r,"2027-01-15 09:30",listOf(PublicCourtEvent("2027-01-15","09:30","Судебное заседание","","Зал 101","hearing")))
        val before=IndependentCalendarProjection.project(r,good).single()
        val candidate=r.monitorCandidate(r.active().single().id)!!
        val t=now+1000
        val (claimed,step)=good.claim(listOf(candidate),IndependentMonitorBudget(t),t)
        val pending=IndependentCalendarProjection.project(r,claimed).single()
        assertEquals(before.case,pending.case);assertEquals(before.checkedAt,pending.checkedAt)
        assertEquals(t,pending.pendingClaimStartedAt);assertFalse(pending.latestAttemptVerified)
        assertFalse(NativeCalendarHandoff.currentIndependent(before,listOf(pending)))
        assertFalse(NativeCalendarHandoff.currentIndependent(pending,listOf(pending)))
        val deadline=(step.decision as IndependentMonitorDecision.Check).claim.expiresAt
        val (recovered,_)=claimed.claim(listOf(candidate),IndependentMonitorBudget(deadline),deadline)
        val after=IndependentCalendarProjection.project(r,recovered).single()
        assertEquals(before.case,after.case);assertEquals(before.checkedAt,after.checkedAt)
        assertNull(after.pendingClaimStartedAt);assertEquals("UNAVAILABLE",after.lastError)
        assertFalse(after.latestAttemptVerified);assertFalse(NativeCalendarHandoff.currentIndependent(after,listOf(after)))
    }
}
