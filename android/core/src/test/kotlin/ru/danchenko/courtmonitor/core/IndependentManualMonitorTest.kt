package ru.danchenko.courtmonitor.core

import java.net.URI
import java.time.Instant
import org.junit.Assert.*
import org.junit.Test

class IndependentManualMonitorTest {
    private val now=Instant.parse("2026-12-20T08:00:00Z").epochSecond
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/10000000-0000-4000-8000-000000000001"
    private val uid="77RS0001-01-2026-000001-01"
    private val c=PersonalReaderCase("33-1/2026","Московский городской суд","Апелляция","2026-12-22 13:15","a".repeat(64),url,uid)
    private val other=PersonalReaderCase("5-КГ26-9999-К2","Верховный Суд Российской Федерации","Верховный Суд РФ","","b".repeat(64),"https://www.vsrf.ru/lk/practice/claims/123456")
    private fun initial()=IndependentMonitorRecord.create("00000000-0000-4000-8000-000000000001")
    private val html="""<html><body><ul class="breadcrumb"><li><a href="/mgs">Московский городской суд</a></li></ul>
      <div class="card-sud"><div class="row"><div class="left">Номер дела</div><div class="right">33-1/2026</div></div>
      <div class="row"><div class="left">Уникальный идентификатор дела</div><div class="right">$uid</div></div>
      <div class="row"><div class="left">Состояние дела</div><div class="right">В производстве</div></div></div>
      <ul><li class="tablist__tab" data-tab="events">Судебные заседания</li><li class="tablist__panel" data-tab="events"><table>
      <thead><tr><th>Дата и время</th><th>Стадия</th><th>Зал</th><th>Результат</th></tr></thead>
      <tbody><tr><td>22.12.2026 13:15</td><td>Судебное заседание</td><td>101</td><td></td></tr></tbody></table></li></ul></body></html>"""
    private fun fixture(code:Int=200,onCall:()->Unit={})=PublicCourtTransport{requested->
        assertEquals(URI(url),requested);onCall();PublicCourtResponse(code,requested,"text/html; charset=utf-8",html.toByteArray())
    }
    private fun check(record:IndependentMonitorRecord,step:IndependentMonitorStep,at:Long,transport:PublicCourtTransport):IndependentMonitorRecord{
        val claim=(step.decision as IndependentMonitorDecision.Check).claim
        val result=PublicCourtMonitor.check(c,record.previous(c),transport,at)
        return record.complete(claim,c,result,at+1)
    }
    @Test fun oldRecordReadsWithoutRewriteAndManualSaveDoesNotPromoteOldOrNewScope(){
        val key=SyncKey(ByteArray(32){it.toByte()})
        val cipher=object:PairingCipher{
            override fun seal(plaintext:ByteArray)=key.seal(plaintext)
            override fun open(blob:ByteArray)=key.open(blob)
        }
        var disk:ByteArray?=null
        val storage=object:PersonalReaderStorage{
            override fun read()=disk?.copyOf()
            override fun write(blob:ByteArray){disk=blob.copyOf()}
            override fun delete(){disk=null}
        }
        val store=EncryptedIndependentMonitorStore(storage,cipher)
        // Pre-feature wire format is identical when default-false fields are omitted.
        val configured=initial().configure(listOf(c),true,true,15,now)
        val (claimed,step)=configured.claim(listOf(c),IndependentMonitorBudget(now),now)
        store.save(claimed)
        val oldBytes=disk!!.copyOf()
        val legacyText=String(cipher.open(oldBytes),Charsets.UTF_8)
        assertFalse(legacyText.contains("\"manual\""));assertFalse(legacyText.contains("\"manualOnly\""))
        assertEquals(claimed,store.load());assertArrayEquals(oldBytes,disk)
        val oldGood=check(store.load()!!,step,now,fixture())
        store.save(oldGood)
        val (newManual,manual)=store.load()!!.claimManual(other,true,now+4)
        assertTrue(manual.decision is IndependentMonitorDecision.Check)
        store.save(newManual)
        val updatedBytes=disk!!.copyOf()
        val updated=String(cipher.open(updatedBytes),Charsets.UTF_8)
        assertTrue(updated.contains("\"manual\":true"));assertTrue(updated.contains("\"manualOnly\":true"))
        val restored=store.load()!!
        assertEquals(oldGood.previous(c),restored.previous(c))
        assertTrue(IndependentMonitorPolicy.selected(restored.schedule,c))
        assertFalse(IndependentMonitorPolicy.selected(restored.schedule,other))
        assertTrue(restored.schedule.active!!.manual)
        assertArrayEquals(updatedBytes,disk)
    }
    @Test fun explicitOneCaseWorksWithAutoOffAndNeverEntersAutomaticScope(){
        assertThrows(IllegalArgumentException::class.java){initial().claimManual(c,false,now)}
        val (claimed,step)=initial().claimManual(c,true,now)
        val claim=(step.decision as IndependentMonitorDecision.Check).claim
        assertTrue(claim.manual);assertFalse(claimed.schedule.enabled)
        assertTrue(claimed.schedule.entries[c.caseRef]!!.manualOnly)
        assertFalse(IndependentMonitorPolicy.selected(claimed.schedule,c))
        assertTrue(claimed.claim(listOf(c),IndependentMonitorBudget(now),now).second.decision is IndependentMonitorDecision.Disabled)
        var calls=0
        val good=check(claimed,step,now,fixture{calls++})
        assertEquals(1,calls);assertEquals("2026-12-22 13:15",good.finding(c)!!.observation!!.nextHearing)
        assertFalse(good.schedule.enabled);assertNull(good.schedule.active)
        val enabled=good.configure(listOf(other),true,true,15,now+10)
        assertEquals(good.previous(c),enabled.previous(c));assertFalse(IndependentMonitorPolicy.selected(enabled.schedule,c))
        val (_,auto)=enabled.claim(listOf(c,other),IndependentMonitorBudget(now+10),now+10)
        assertEquals(other.caseRef,(auto.decision as IndependentMonitorDecision.Check).claim.ref)
    }
    @Test fun samePersistedLeaseBlocksManualAndAutomaticDuplicatesWithoutEnrollingUnselected(){
        val configured=initial().configure(listOf(other),true,true,15,now)
        val (running,auto)=configured.claim(listOf(other,c),IndependentMonitorBudget(now),now)
        assertFalse((auto.decision as IndependentMonitorDecision.Check).claim.manual)
        val (held,attempt)=running.claimManual(c,true,now+1)
        assertEquals(running,held);assertTrue(attempt.decision is IndependentMonitorDecision.RetryAfter)
        val finished=running.complete((auto.decision as IndependentMonitorDecision.Check).claim,other,
            PublicCourtResult(PublicCourtStatus.UNAVAILABLE,null),now+1)
        val (manual,step)=finished.claimManual(c,true,now+2)
        assertTrue((step.decision as IndependentMonitorDecision.Check).claim.manual)
        assertTrue(manual.schedule.enabled);assertTrue(manual.schedule.entries[c.caseRef]!!.manualOnly)
        val (same,concurrent)=manual.claim(listOf(c,other),IndependentMonitorBudget(now+3),now+3)
        assertEquals(manual,same);assertTrue(concurrent.decision is IndependentMonitorDecision.RetryAfter)
        assertTrue(manual.claimManual(c,true,now+3).second.decision is IndependentMonitorDecision.RetryAfter)
    }
    @Test fun manualHonorsFailureBackoffAndCaptchaUntilExplicitReview(){
        val (running,step)=initial().claimManual(c,true,now)
        val offline=check(running,step,now,fixture(503))
        assertEquals("UNAVAILABLE",offline.finding(c)!!.lastError)
        assertTrue(offline.claimManual(c,true,now+61).second.decision is IndependentMonitorDecision.RetryAfter)
        val due=offline.schedule.entries[c.caseRef]!!.dueAt
        val (retry,again)=offline.claimManual(c,true,due)
        val challenge=check(retry,again,due,fixture(429))
        assertEquals("MANUAL_REQUIRED",challenge.finding(c)!!.lastError)
        assertTrue(challenge.claimManual(c,true,due+86400).second.decision is IndependentMonitorDecision.NoEligibleCases)
        val resumed=challenge.copy(schedule=IndependentMonitorPolicy.resume(challenge.schedule,c.caseRef!!,true,due+86400))
        assertFalse(resumed.schedule.enabled);assertTrue(resumed.claimManual(c,true,due+86400).second.decision is IndependentMonitorDecision.Check)
    }
    @Test fun successfulManualRefreshStillHonorsCourtesyAndChangedManualIdentityDoesNotReuseObservation(){
        val (running,step)=initial().claimManual(c,true,now)
        val good=check(running,step,now,fixture())
        assertTrue(good.claimManual(c,true,now+2).second.decision is IndependentMonitorDecision.RetryAfter)
        val (again,repeat)=good.claimManual(c,true,now+4)
        assertTrue((repeat.decision as IndependentMonitorDecision.Check).claim.manual)
        val refreshed=check(again,repeat,now+4,fixture())
        val changed=c.copy(number="33-2/2026")
        val (fresh,action)=refreshed.claimManual(changed,true,now+8)
        assertTrue(action.decision is IndependentMonitorDecision.Check)
        assertNull(fresh.previous(changed));assertNull(fresh.previous(c))
        assertFalse(fresh.schedule.enabled);assertTrue(fresh.schedule.entries[c.caseRef]!!.manualOnly)
    }
}
