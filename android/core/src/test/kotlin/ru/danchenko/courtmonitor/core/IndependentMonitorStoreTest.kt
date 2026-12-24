package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class IndependentMonitorStoreTest {
    private val now=1_800_000_000L
    private val registryId="00000000-0000-4000-8000-000000000001"
    private val ref="a".repeat(64)
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001"
    private val case=PersonalReaderCase("33-111/2027","Синтетический городской суд","Апелляция","",ref,url,null)
    private fun configured()=IndependentMonitorRecord.create(registryId).configure(listOf(case),true,true,15,now)
    private fun observation(at:Long)=PublicCourtObservation(ref,url,null,"SYN_STATUS","","2027-01-15 10:00",at,emptyList())
    @Test fun encryptedAtomicPersistenceAndLastGoodSurvivesFailureDisableAndRestart(){
        val key=SyncKey(ByteArray(32){it.toByte()})
        val cipher=object:PairingCipher{
            override fun seal(plaintext:ByteArray)=key.seal(plaintext)
            override fun open(blob:ByteArray)=key.open(blob)
        }
        var disk:ByteArray?=null
        var failWrite=false
        val storage=object:PersonalReaderStorage{
            override fun read()=disk?.copyOf()
            override fun write(blob:ByteArray){if(failWrite)throw IllegalStateException();disk=blob.copyOf()}
            override fun delete(){disk=null}
        }
        val store=EncryptedIndependentMonitorStore(storage,cipher)
        assertNull(store.load())
        val initial=configured()
        val (claimed,step)=initial.claim(listOf(case),IndependentMonitorBudget(now),now)
        val active=(step.decision as IndependentMonitorDecision.Check).claim
        store.save(claimed);assertEquals(claimed,store.load())
        assertFalse(String(disk!!,Charsets.UTF_8).contains(url))
        val checked=claimed.complete(active,case,PublicCourtResult(PublicCourtStatus.VERIFIED,observation(now)),now+1)
        store.save(checked)
        val t=now+901
        val (retry,next)=store.load()!!.claim(listOf(case),IndependentMonitorBudget(t),t)
        val failed=retry.complete((next.decision as IndependentMonitorDecision.Check).claim,case,
            PublicCourtResult(PublicCourtStatus.UNAVAILABLE,observation(now)),t+1)
        assertEquals(observation(now),failed.previous(case))
        assertEquals("UNAVAILABLE",failed.finding(case)!!.lastError)
        val off=failed.configure(emptyList(),false,true,15,t+2)
        store.save(off);assertFalse(store.load()!!.schedule.enabled)
        assertEquals(observation(now),store.load()!!.previous(case))
        val original=disk!!.copyOf();failWrite=true
        assertThrows(IndependentMonitorStoreException::class.java){store.save(checked)}
        assertArrayEquals(original,disk)
        assertEquals(off,store.load())
        disk=disk!!.copyOf().apply{this[lastIndex]=(this[lastIndex].toInt() xor 1).toByte()}
        val tampered=disk!!.copyOf()
        assertThrows(IndependentMonitorStoreException::class.java){store.load()}
        assertArrayEquals(tampered,disk)
    }
    @Test fun staleIdentityAndUnverifiedResultCannotReplaceGoodFindings(){
        val (claimed,step)=configured().claim(listOf(case),IndependentMonitorBudget(now),now)
        val active=(step.decision as IndependentMonitorDecision.Check).claim
        assertThrows(IllegalArgumentException::class.java){claimed.complete(active,case.copy(number="33-999/2027"),
            PublicCourtResult(PublicCourtStatus.VERIFIED,observation(now)),now+1)}
        assertThrows(IllegalArgumentException::class.java){claimed.complete(active,case,
            PublicCourtResult(PublicCourtStatus.VERIFIED,observation(now).copy(publicUrl="https://evil.invalid/")),now+1)}
        val checked=claimed.complete(active,case,PublicCourtResult(PublicCourtStatus.VERIFIED,observation(now)),now+1)
        val changed=case.copy(number="33-999/2027")
        assertNull(checked.previous(changed))
        val selected=checked.configure(listOf(changed),true,true,15,now+2)
        assertNull(selected.previous(changed))
        assertNull(selected.previous(case))
        assertThrows(IllegalArgumentException::class.java){checked.complete(active,case,
            PublicCourtResult(PublicCourtStatus.VERIFIED,observation(now)),now+2)}
    }
}
