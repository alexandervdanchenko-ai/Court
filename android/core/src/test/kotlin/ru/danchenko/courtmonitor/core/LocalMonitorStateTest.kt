package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class LocalMonitorStateTest {
    private val binding="b".repeat(64)
    private val ref="a".repeat(64)
    private val url="https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef"
    private val base=PersonalReaderCase("1","Суд","Первая","2027-01-15",ref,url,null)
    private val obs=PublicCourtObservation(ref,url,null,"New","", "2027-02-01 09:00",200L,emptyList())

    @Test fun defaultOffExplicitSelectionAndLastKnownWins() {
        val blank=LocalMonitorState(binding)
        assertFalse(blank.enabled)
        val selected=blank.select(listOf(base),100,true,30)
        val good=selected.observed(obs,changed=true)
        val newerPc=PersonalReaderSnapshot(300,listOf(base.copy(nextHearing="2027-01-20")))
        val merged=good.merge(newerPc).failed(ref,"NETWORK",400)
        assertEquals("2027-02-01 09:00",merged.entries.single().effectiveCase().nextHearing)
        assertEquals("2027-01-20",merged.entries.single().case.nextHearing)
        assertEquals(obs,merged.entries.single().observation)
        assertEquals("NETWORK",merged.entries.single().lastError)
        assertTrue(merged.entries.single().lastChanged)
        assertEquals(merged,merged.observed(obs)) // late previous success cannot overwrite newer attempt
        val off=merged.select(listOf(merged.entries.single().case),100,false,30)
        assertFalse(off.enabled);assertEquals(obs,off.entries.single().observation)
        assertEquals(300L,off.entries.single().pcGenerated)
    }

    @Test fun identityConflictAndNoAutomaticAddition() {
        val selected=LocalMonitorState(binding).select(listOf(base),100,true,30).observed(obs)
        val changed=base.copy(publicUrl="https://kad.arbitr.ru/Card/99999999-89ab-cdef-0123-456789abcdef")
        val conflict=selected.merge(PersonalReaderSnapshot(120,listOf(changed,base.copy(caseRef="c".repeat(64)))))
        assertTrue(conflict.entries.single().identityConflict)
        assertEquals(obs,conflict.entries.single().observation)
        val reset=conflict.select(listOf(changed),120,true,30)
        assertFalse(reset.entries.single().identityConflict)
        assertNull(reset.entries.single().observation)
        assertThrows(IllegalArgumentException::class.java){
            selected.select(listOf(base,base),120,true,30)
        }
        assertThrows(IllegalArgumentException::class.java){
            selected.select(listOf(base.copy(publicUrl=null)),120,true,30)
        }
    }

    @Test fun encryptedStoreSeparatesCurrentSelectionAndBinding() {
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
        val store=EncryptedLocalMonitorStore(storage,cipher)
        assertNull(store.loadCurrent())
        val state=store.load(binding).select(listOf(base),100,false,30)
        store.save(state)
        assertFalse(String(disk!!,Charsets.UTF_8).contains(url))
        assertEquals(state,store.loadCurrent())
        val another=store.load("d".repeat(64))
        assertFalse(another.enabled);assertTrue(another.entries.isEmpty())
        assertNull(store.loadCurrent())
    }

    @Test fun publicLinkAdmission() {
        assertTrue(PublicMonitorLink.eligible(base))
        assertNotNull(PublicMonitorLink.safeUrl("https://court.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123"))
        assertNotNull(PublicMonitorLink.safeUrl("https://www.mos-gorsud.ru/rs/tushinskij/services/cases/criminal-materials/details/01234567-89ab-cdef-0123-456789abcdef"))
        for(bad in listOf("https://kad.arbitr.ru.evil.invalid/Card/01234567-89ab-cdef-0123-456789abcdef",
            "http://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef",
            "https://court.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123&token=secret",
            "https://court.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=123&case_id=456",
            "https://ksrf.ru/CurrentStatus.php?fio=PRIVATE"))
            assertNull(PublicMonitorLink.safeUrl(bad))
    }
}
