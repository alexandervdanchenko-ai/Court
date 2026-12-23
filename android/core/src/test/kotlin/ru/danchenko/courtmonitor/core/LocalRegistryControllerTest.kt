package ru.danchenko.courtmonitor.core

import java.util.ArrayDeque
import java.util.concurrent.Executor
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import org.junit.Assert.*
import org.junit.Test

class LocalRegistryControllerTest {
    private val now=1_800_000_000L
    private class Disk:PersonalReaderStorage {
        var bytes:ByteArray?=null
        var fail=false
        override fun read()=bytes?.copyOf()
        override fun write(blob:ByteArray){if(fail)throw IllegalStateException();bytes=blob.copyOf()}
        override fun delete(){bytes=null}
    }

    private class Harness {
        val disk=Disk()
        private val key=SecretKeySpec(ByteArray(32).also{SecureRandom().nextBytes(it)},"AES")
        val store=EncryptedLocalCaseRegistryStore(disk,object:PairingCipher{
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
        })
        val jobs=ArrayDeque<Runnable>()
        val ui=ArrayDeque<()->Unit>()
        val controller=LocalRegistryController(store,Executor{jobs.add(it)},{ui.add(it)})
        val results=mutableListOf<LocalRegistryUiResult>()
        fun job()=jobs.removeFirst().run()
        fun callback()=ui.removeFirst().invoke()
    }

    @Test fun noParallelWriteAndStaleGenerationCantOverwrite() {
        val h=Harness()
        assertTrue(h.controller.open({h.results.add(it)}))
        assertFalse(h.controller.open({h.results.add(it)}))
        h.job();h.callback()
        val initial=(h.results.last() as LocalRegistryUiResult.Ready).state
        assertTrue(h.controller.change(initial.generation,{it.addManual(LocalCaseFields(number="1/2026"),now=now)},{h.results.add(it)}))
        assertFalse(h.controller.change(initial.generation,{it.addManual(LocalCaseFields(number="2/2026"),now=now)},{h.results.add(it)}))
        h.job();h.callback()
        val saved=(h.results.last() as LocalRegistryUiResult.Ready).state
        assertEquals(1,saved.active().size)
        assertTrue(h.controller.change(initial.generation,{it.addManual(LocalCaseFields(number="3/2026"),now=now)},{h.results.add(it)}))
        h.job();h.callback()
        assertEquals(LocalRegistryUiResult.Failed,h.results.last())
        assertEquals(saved,h.store.load())
    }

    @Test fun hideDuringWriteNeverRevivesOldScreen() {
        val h=Harness()
        h.controller.open({h.results.add(it)});h.job();h.callback()
        val initial=(h.results.last() as LocalRegistryUiResult.Ready).state
        h.results.clear()
        h.controller.change(initial.generation,{it.addManual(LocalCaseFields(number="1/2026"),now=now)},{h.results.add(it)})
        h.controller.hide()
        h.job();h.callback()
        assertTrue(h.results.isEmpty())
        assertEquals(1,h.store.load()!!.active().size)
        h.controller.reload({h.results.add(it)});h.job();h.callback()
        assertEquals(1,(h.results.single() as LocalRegistryUiResult.Ready).state.active().size)
    }

    @Test fun failedWriteReportsFailureAndDoesNotInventSavedState() {
        val h=Harness()
        h.controller.open({h.results.add(it)});h.job();h.callback()
        val initial=(h.results.last() as LocalRegistryUiResult.Ready).state
        h.disk.fail=true
        h.controller.change(initial.generation,{it.addManual(LocalCaseFields(number="1/2026"),now=now)},{h.results.add(it)})
        h.job();h.callback()
        assertEquals(LocalRegistryUiResult.Failed,h.results.last())
        assertEquals(initial,h.store.load())
    }
}
