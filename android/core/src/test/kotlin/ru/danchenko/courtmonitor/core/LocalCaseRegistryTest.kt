package ru.danchenko.courtmonitor.core

import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import org.junit.Assert.*
import org.junit.Test

class LocalCaseRegistryTest {
    private val now=1_800_000_000L
    private val binding="a".repeat(64)
    private val other="b".repeat(64)
    private val ref="c".repeat(64)
    private val second="d".repeat(64)
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/01234567-1234-1234-1234-123456789abc"
    private val url2="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/11234567-1234-1234-1234-123456789abc"
    private val uid="77RS0001-01-2026-001234-56"
    private val fields=LocalCaseFields("33-1/2026","Московский городской суд","Апелляция",url,uid)
    private fun pc(reference:String=ref,publicUrl:String=url,hearing:String="2027-01-20 10:00",number:String=fields.number)=
        PersonalReaderCase(number,fields.court,fields.instance,hearing,reference,publicUrl,uid)
    private fun snap(case:PersonalReaderCase=pc(),time:Long=now)=PersonalReaderSnapshot(time,listOf(case))

    private fun reject(fn:()->Unit) {
        try{fn();fail("Expected rejection")}catch(_:IllegalArgumentException){}
    }
    private fun denied(fn:()->Unit) {
        try{fn();fail("Expected protected storage rejection")}catch(_:LocalCaseRegistryException){}
    }

    @Test fun manualUrlOrNumberAndStableLocalIdentity() {
        var state=LocalCaseRegistry.create().addManual(LocalCaseFields(publicUrl=url),"Ссылка",now=now)
        val initial=state.active().single()
        assertNull(state.monitorCandidate(initial.id))
        state=state.editManualFields(initial.id,initial.revision,fields,true,now+1)
        val filled=state.active().single()
        val monitor=state.monitorCandidate(filled.id)!!
        assertEquals(initial.id,filled.id)
        assertTrue(PublicMonitorLink.validRef(monitor.caseRef))
        assertEquals(url,monitor.publicUrl)
        state=state.editLocal(filled.id,filled.revision,"Моё дело","Личная заметка",now+2)
        assertEquals(monitor.caseRef,state.monitorCandidate(initial.id)!!.caseRef)
        state=state.addManual(LocalCaseFields(number="33-1/2026"),now=now+3)
        assertEquals(2,state.active().size) // same number alone is not identity
        assertNotEquals(initial.id,state.active().last().id)
        reject{state.addManual(LocalCaseFields(publicUrl=url),now=now)}
        reject{state.addManual(LocalCaseFields(publicUrl="https://evil.invalid/card?token=x"),now=now)}
        reject{state.addManual(LocalCaseFields(),now=now)}
        assertFalse(state.toString().contains("Личная заметка"))
    }

    @Test fun archiveDeleteConfirmationAndImportedTombstone() {
        var state=LocalCaseRegistry.create().importSelected(binding,snap(),setOf(ref),true,now)
        var row=state.active().single()
        reject{state.archive(row.id,row.revision,false,now)}
        state=state.archive(row.id,row.revision,true,now+1)
        assertTrue(state.active().isEmpty())
        row=state.archived().single()
        reject{state.restoreArchived(row.id,row.revision-1,true,now+2)}
        state=state.restoreArchived(row.id,row.revision,true,now+2)
        row=state.active().single()
        state=state.editLocal(row.id,row.revision,"Локальная метка","Удаляемый текст",now+3)
        row=state.active().single()
        reject{state.delete(row.id,row.revision,false,now)}
        state=state.delete(row.id,row.revision,true,now+4)
        val tombstone=state.entries.single()
        assertEquals(LocalCaseStage.DELETED,tombstone.stage)
        assertNull(tombstone.fields)
        assertEquals("",tombstone.title)
        assertEquals("",tombstone.notes)
        assertEquals("",tombstone.pc!!.hearing)
        assertNull(state.find(row.id))
        assertEquals(state,state.refreshImported(binding,snap(time=now+5),now+5))
        reject{state.importSelected(binding,snap(time=now+5),setOf(ref),true,now+5)}
    }

    @Test fun importedReconciliationDoesNotGuessOrOverwriteLocalNotes() {
        var state=LocalCaseRegistry.create().addManual(fields.copy(publicUrl=url.replace("www.","")),"Моя метка","Мои заметки",now)
        val manual=state.active().single()
        reject{state.importSelected(binding,snap(),setOf(ref),true,now)}
        reject{state.linkManual(manual.id,manual.revision,binding,snap(pc(publicUrl=url2)),ref,true,now)}
        reject{state.linkManual(manual.id,manual.revision,binding,snap(),ref,false,now)}
        state=state.linkManual(manual.id,manual.revision,binding,snap(),ref,true,now)
        assertEquals(manual.id,state.active().single().id)
        val newer=snap(pc(hearing="2027-02-20 12:00"),now+10)
        state=state.refreshImported(binding,newer,now+10)
        val row=state.active().single()
        assertEquals("Моя метка",row.title)
        assertEquals("Мои заметки",row.notes)
        assertEquals("2027-02-20 12:00",row.pc!!.hearing)
        assertEquals(state,state.refreshImported(binding,snap(time=now),now+11))
        assertEquals(state,state.refreshImported(other,newer,now+11))
        assertEquals(state,state.refreshImported(binding,PersonalReaderSnapshot(now+11,emptyList()),now+11))
        val drift=snap(pc(publicUrl=url2),now+12)
        state=state.refreshImported(binding,drift,now+12)
        val conflicted=state.active().single()
        assertTrue(conflicted.pc!!.identityConflict)
        assertEquals(url,conflicted.fields!!.publicUrl)
        assertNull(state.monitorCandidate(conflicted.id))
        assertEquals(state,state.refreshImported(binding,drift,now+13))
        reject{state.resolveConflict(conflicted.id,conflicted.revision,binding,drift,false,now+13)}
        reject{state.resolveConflict(conflicted.id,conflicted.revision,other,drift,true,now+13)}
        reject{state.resolveConflict(conflicted.id,conflicted.revision,binding,newer,true,now+13)}
        state=state.resolveConflict(conflicted.id,conflicted.revision,binding,drift,true,now+13)
        assertEquals(manual.id,state.active().single().id)
        assertEquals(url2,state.active().single().fields!!.publicUrl)
        assertEquals("Мои заметки",state.active().single().notes)
    }

    @Test fun explicitImportOnlyStableRefsAndNoAutomaticAddition() {
        val empty=LocalCaseRegistry.create()
        val anonymous=PersonalReaderCase("33-9/2026","Суд","Апелляция","")
        val snapshot=PersonalReaderSnapshot(now,listOf(pc(),pc(second,url2),anonymous))
        assertEquals(empty,empty.refreshImported(binding,snapshot,now))
        reject{empty.importSelected(binding,snapshot,setOf(ref),false,now)}
        reject{empty.importSelected(binding,snapshot,setOf("e".repeat(64)),true,now)}
        val selected=empty.importSelected(binding,snapshot,setOf(second),true,now)
        assertEquals(second,selected.active().single().pc!!.caseRef)
        assertEquals(selected,selected.refreshImported(binding,snapshot,now+1))
        reject{empty.importSelected(binding,PersonalReaderSnapshot(now,listOf(pc(),pc())),setOf(ref),true,now)}
    }

    private class MemoryStorage:PersonalReaderStorage {
        var blob:ByteArray?=null
        var failWrite=false
        override fun read()=blob?.copyOf()
        override fun write(blob:ByteArray){if(failWrite)throw IllegalStateException();this.blob=blob.copyOf()}
        override fun delete(){blob=null}
    }

    private class FixtureCipher:PairingCipher {
        private val key=SecretKeySpec(ByteArray(32).also{SecureRandom().nextBytes(it)},"AES")
        override fun seal(plaintext:ByteArray):ByteArray {
            val cipher=Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE,key)
            return cipher.iv+cipher.doFinal(plaintext)
        }
        override fun open(blob:ByteArray):ByteArray {
            val cipher=Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE,key,GCMParameterSpec(128,blob.copyOfRange(0,12)))
            return cipher.doFinal(blob,12,blob.size-12)
        }
    }

    @Test fun encryptedPersistenceAtomicFailureAndStaleGeneration() {
        val storage=MemoryStorage()
        val cipher=FixtureCipher()
        val store=EncryptedLocalCaseRegistryStore(storage,cipher)
        val empty=store.openOrCreate()
        val state=store.update(empty.generation){it.addManual(fields,"Секрет","SECRET_NOTE_SYNTHETIC",now)}
        assertFalse(storage.blob!!.toString(Charsets.UTF_8).contains("SECRET_NOTE_SYNTHETIC"))
        val reopened=EncryptedLocalCaseRegistryStore(storage,cipher)
        assertEquals(state,reopened.load())
        val original=storage.blob!!.copyOf()
        denied{store.update(empty.generation){it.addManual(LocalCaseFields(number="2/2026"),now=now)}}
        assertArrayEquals(original,storage.blob)
        storage.failWrite=true
        denied{store.update(state.generation){it.editLocal(it.entries[0].id,1,"Новая метка","Исправление",now+1)}}
        assertArrayEquals(original,storage.blob)
        storage.failWrite=false
        storage.blob=original.copyOf().apply{this[lastIndex]=(this[lastIndex].toInt() xor 1).toByte()}
        val tampered=storage.blob!!.copyOf()
        denied{reopened.openOrCreate()}
        assertArrayEquals(tampered,storage.blob)
        storage.blob=original
        denied{store.eraseRegistry(false,state.registryId)}
        assertEquals(state,store.load())
        store.eraseRegistry(true,state.registryId)
        assertNull(store.load())
    }

    @Test fun largeRegistryDoesNotSilentlyTruncate() {
        val storage=MemoryStorage()
        val store=EncryptedLocalCaseRegistryStore(storage,FixtureCipher())
        val cases=(1..1100).map{i->
            val reference="%064x".format(i)
            val card="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/01234567-1234-1234-1234-"+("%012x".format(i))
            pc(reference,card,number="2-${i}/2026")
        }
        val empty=store.openOrCreate()
        val imported=store.update(empty.generation){it.importSelected(binding,PersonalReaderSnapshot(now,cases),
            cases.map{c->c.caseRef!!}.toSet(),true,now)}
        assertEquals(1100,imported.active().size)
        assertEquals(1100,store.load()!!.active().size)
    }
    @Test fun explicitlyImportedDetailsRetainOwnTimestampAndTombstoneClearsThem(){
        val details=PersonalCaseDetails("conversation","2027-01-20","10:00","SYN_ROOM",listOf("SYN_P"),listOf("SYN_D"),true)
        var state=LocalCaseRegistry.create().importSelected(binding,snap(pc().copy(details=details)),setOf(ref),true,now)
        val row=state.active().single();assertEquals(details,row.pc!!.publicDetails);assertEquals(now,row.pc!!.publicDetailsGenerated)
        state=state.refreshImported(binding,snap(time=now+1),now+1)
        val refreshed=state.active().single();assertEquals(details,refreshed.pc!!.publicDetails);assertEquals(now,refreshed.pc!!.publicDetailsGenerated)
        assertNull(state.monitorCandidate(row.id)!!.details)
        state=state.refreshImported(binding,snap(pc().copy(nextHearing="2027-01-25 11:00"),time=now+2),now+2)
        val rescheduled=state.active().single()
        assertNull(rescheduled.pc!!.publicDetails!!.hearingDate);assertNull(rescheduled.pc!!.publicDetails!!.hearingTime)
        assertEquals("unknown",rescheduled.pc!!.publicDetails!!.hearingType);assertEquals("",rescheduled.pc!!.publicDetails!!.room)
        assertEquals(listOf("SYN_P"),rescheduled.pc!!.publicDetails!!.plaintiffs)
        assertEquals(now,rescheduled.pc!!.publicDetailsGenerated)
        state=state.delete(row.id,rescheduled.revision,true,now+3)
        assertNull(state.entries.single().pc!!.publicDetails);assertNull(state.entries.single().pc!!.publicDetailsGenerated)
    }

}
