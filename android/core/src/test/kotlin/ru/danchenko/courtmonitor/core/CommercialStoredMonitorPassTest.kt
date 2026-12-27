package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Consent
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.CurrentAuthority
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Constraints
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.JobTicket

class CommercialStoredMonitorPassTest {
    private val stamp=1_800_000_000L
    private val binding="a".repeat(64)
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001"
    private class Mem:PersonalReaderStorage {
        var blob:ByteArray?=null
        var fail=false
        var writes=0
        override fun read()=blob?.copyOf()
        override fun write(blob:ByteArray){if(fail)throw IllegalStateException();this.blob=blob.copyOf();writes++}
        override fun delete(){blob=null}
    }
    private inner class Fixture {
        val lock=Any()
        val registryDisk=Mem()
        val monitorDisk=Mem()
        // Public deterministic test labels. Separate in-memory stores/ciphers;
        // never used to open platform storage or obtain actual credentials.
        fun cipher(label:Int):PairingCipher {
            val key=SyncKey(ByteArray(32){(it+label).toByte()})
            return object:PairingCipher{
                override fun seal(plaintext:ByteArray)=key.seal(plaintext)
                override fun open(blob:ByteArray)=key.open(blob)
            }
        }
        val registry=EncryptedLocalCaseRegistryStore(registryDisk,cipher(1))
        val monitor=EncryptedIndependentMonitorStore(monitorDisk,cipher(2))
        val r=registry.openOrCreate().let { first ->
            registry.update(first.generation){ it.addManual(LocalCaseFields("33-111/2027","Синтетический городской суд","Апелляция",url),now=stamp) }
        }
        val row=r.active().single()
        val candidate=r.monitorCandidate(row.id)!!
        val initial=IndependentMonitorRecord.create(r.registryId).configure(listOf(candidate),true,true,15,stamp)
        var admission:CommercialStoredMonitorPass.LocalAdmission?=CommercialStoredMonitorPass.LocalAdmission(
            CurrentAuthority(binding,stamp+3600,true),Consent(binding,1,true,15,1),
            Constraints(true,true,true,true),r.registryId,r.generation,setOf(row.id))
        var now=stamp
        init {monitor.save(initial)}
        fun store()=CommercialStoredMonitorPass(lock,registry,monitor,{admission},{now})
    }
    @Test fun persistedRecordMustMatchExactSelectionAndLiveGeneration(){
        val f=Fixture()
        assertEquals(listOf(f.candidate),f.store().transaction{current()!!.publicCandidates})
        val good=f.admission!!
        for(bad in listOf(null,good.copy(registryGeneration=good.registryGeneration+1),
                good.copy(selectedLocalIds=setOf("00000000-0000-4000-8000-000000000099")),
                good.copy(consent=good.consent.copy(enabled=false)))){
            f.admission=bad
            assertNull(f.store().transaction{current()})
        }
        assertEquals(1,f.monitorDisk.writes)
    }

    @Test fun realRecordStoreCommitsClaimAndVerifiedResultAndRestartsWithoutManufacturingConsent(){
        val f=Fixture()
        val ticket=JobTicket(binding,1,15)
        var calls=0
        val runner=CommercialIndependentMonitorPass(f.store(),{case,_,started->
            assertEquals(2,f.monitorDisk.writes)
            assertNotNull(f.monitor.load()!!.schedule.active)
            assertEquals(f.candidate,case)
            calls++;f.now++
            PublicCourtResult(PublicCourtStatus.VERIFIED,PublicCourtObservation(case.caseRef!!,url,null,
                "SYN_STATUS","","2027-01-15 10:00",started,emptyList()))
        },{f.now})
        assertEquals(CommercialIndependentMonitorPass.End.DEFERRED,runner.run(ticket){false})
        assertEquals(1,calls);assertEquals(3,f.monitorDisk.writes)
        assertNotNull(f.store().transaction{current()!!.record.previous(f.candidate)})
        f.admission=null
        assertNull(f.store().transaction{current()})
        assertEquals(3,f.monitorDisk.writes)
    }

    @Test fun missingOrCorruptStoreAndWriteFailureNeverEnterChecker(){
        val f=Fixture()
        val runner=CommercialIndependentMonitorPass(f.store(),{_,_,_->fail("not admitted");error("not admitted")},{f.now})
        val ticket=JobTicket(binding,1,15)
        val prior=f.monitorDisk.blob!!.copyOf()
        f.monitorDisk.fail=true
        assertEquals(CommercialIndependentMonitorPass.End.FAILED,runner.run(ticket){false})
        assertArrayEquals(prior,f.monitorDisk.blob)
        f.monitorDisk.fail=false;f.monitorDisk.blob=null
        assertEquals(CommercialIndependentMonitorPass.End.BLOCKED,runner.run(ticket){false})
        assertNull(f.monitorDisk.blob)
        f.monitorDisk.blob=prior.copyOf().apply{this[lastIndex]=(this[lastIndex].toInt() xor 1).toByte()}
        val corrupt=f.monitorDisk.blob!!.copyOf()
        assertEquals(CommercialIndependentMonitorPass.End.FAILED,runner.run(ticket){false})
        assertArrayEquals(corrupt,f.monitorDisk.blob)
    }

    @Test fun revocationAtFinalWriteBoundaryAndEscapedTransactionDenied(){
        val f=Fixture()
        val s=f.store()
        val (claim,_)=f.initial.claim(listOf(f.candidate),IndependentMonitorBudget(stamp),stamp)
        val old=f.admission
        assertFalse(s.transaction{
            save(f.initial,claim){f.admission=null;true}
        })
        assertEquals(f.initial,f.monitor.load())
        f.admission=old
        val tx=s.transaction{this}
        assertThrows(IllegalStateException::class.java){tx.current()}
    }
}
