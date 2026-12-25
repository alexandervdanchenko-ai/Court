package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class ScopedPublicPresentationFixtureTest {
    private val now = 1760000000L
    private val binding = "b".repeat(64)
    private val pcRef = "a".repeat(64)
    private val url = "https://www.mos-gorsud.ru/rs/synthetic/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001"
    private val uid = "00RS0000-00-2028-000001-00"
    private val source = PersonalReaderCase("33-1/2028","Synthetic Court","Апелляция","2028-02-29 10:15",
        pcRef,url,uid,PersonalCaseDetails("unknown",null,null,"Synthetic unverified PC room",
            listOf("Synthetic PC name"),emptyList(),false))
    private data class Setup(val snapshot: PersonalReaderSnapshot,val registry: LocalCaseRegistry,
                             val id: String,val candidate: PersonalReaderCase)
    private fun setup(row: PersonalReaderCase = source): Setup {
        val snapshot = PersonalReaderSnapshot(now-5,listOf(row))
        val registry = LocalCaseRegistry.create().importSelected(binding,snapshot,setOf(pcRef),true,now-4)
        val id = registry.active().single().id
        return Setup(snapshot,registry,id,registry.monitorCandidate(id)!!)
    }
    private fun observation(s: Setup, priorParties: Boolean = false, ambiguous: Boolean = false,
                            marked: Boolean = true): PublicCourtObservation {
        val event = PublicCourtEvent("2028-02-29","10:15","Synthetic event","","Synthetic Room",
            if (marked) "hearing" else null)
        return PublicCourtObservation(s.candidate.caseRef!!,s.candidate.publicUrl!!,s.candidate.uid,
            "Synthetic status","","2028-02-29 10:15",now-2,
            if (ambiguous) listOf(event,event.copy(place="Conflicting synthetic room")) else listOf(event),
            MgsPublicParties(listOf("Synthetic plaintiff"),listOf("Synthetic defendant"),if(priorParties) now-3 else now-2))
    }
    private fun monitor(s: Setup, obs: PublicCourtObservation = observation(s),
                        status: PublicCourtStatus = PublicCourtStatus.VERIFIED): IndependentMonitorRecord {
        val (claimed,step)=IndependentMonitorRecord.create(s.registry.registryId)
            .claimManual(s.candidate,true,now-3)
        val decision=step.decision as IndependentMonitorDecision.Check
        return claimed.complete(decision.claim,s.candidate,PublicCourtResult(status,obs),now-1)
    }
    private fun present(s: Setup, m: IndependentMonitorRecord = monitor(s),
                        snapshot: PersonalReaderSnapshot = s.snapshot, scope: String = binding,
                        at: Long = now) =
        ScopedPublicPresentationFixture.project(s.registry,s.id,scope,snapshot,pcRef,m,at)
    @Test fun exactScopedLanLinkAndFreshLocalFacts() {
        val s=setup()
        assertNotEquals(pcRef,s.candidate.caseRef)
        val view=present(s)!!
        assertEquals(url,view.publicUrl)
        val hearing=requireNotNull(view.hearing); val parties=requireNotNull(view.parties)
        assertEquals("Synthetic Room",hearing.room)
        assertEquals("hearing",hearing.type)
        assertEquals("2028-02-29",hearing.date)
        assertEquals(now-2,hearing.checkedAt)
        assertEquals(listOf("Synthetic plaintiff"),parties.plaintiffs)
        assertEquals(now-2,parties.checkedAt)
        assertFalse(view.toString().contains("Synthetic Court"))
        assertFalse(parties.toString().contains("plaintiff"))
    }
    @Test fun anonymousV3OrWrongIdentityAndScopeCannotEnrich() {
        val s=setup()
        assertNull(present(s,scope="c".repeat(64)))
        assertNull(present(s,snapshot=s.snapshot.copy(cases=listOf(source.copy(caseRef=null,publicUrl=null,uid=null,details=null)))))
        assertNull(present(s,snapshot=s.snapshot.copy(cases=listOf(source.copy(uid=null)))))
        assertNull(present(s,snapshot=s.snapshot.copy(cases=listOf(source.copy(publicUrl=url.replace("appeal-civil","civil"))))))
        assertNull(present(s,snapshot=s.snapshot.copy(cases=listOf(source.copy(instance="Первая инстанция")))))
        assertNull(present(s,snapshot=s.snapshot.copy(cases=listOf(source,source.copy(caseRef="d".repeat(64))))))
        assertNull(present(s,snapshot=s.snapshot.copy(generated=now-4)))
        assertNull(present(s,m=IndependentMonitorRecord.create(LocalCaseRegistry.create().registryId)))
        val kad=setup(source.copy(publicUrl="https://kad.arbitr.ru/Card/00000000-0000-4000-8000-000000000001"))
        assertNull(present(kad,m=IndependentMonitorRecord.create(kad.registry.registryId)))
    }
    @Test fun oldOrAmbiguousFactsStayAbsent() {
        val s=setup()
        val oldParty=present(s,monitor(s,observation(s,priorParties=true)))!!
        assertNotNull(oldParty.hearing);assertNull(oldParty.parties)
        val ambiguous=present(s,monitor(s,observation(s,ambiguous=true)))!!
        assertNull(ambiguous.hearing);assertNotNull(ambiguous.parties)
        val unmarked=present(s,monitor(s,observation(s,marked=false)))!!
        assertNull(unmarked.hearing)
        val failed=present(s,monitor(s,status=PublicCourtStatus.PARTIAL))!!
        assertNull(failed.hearing);assertNull(failed.parties)
        val (pending,_) = monitor(s).claimManual(s.candidate,true,now+2)
        val pendingView=present(s,pending,at=now+3)!!
        assertNull(pendingView.hearing);assertNull(pendingView.parties)
        assertNull(present(s,at=now+3601))
    }
}
