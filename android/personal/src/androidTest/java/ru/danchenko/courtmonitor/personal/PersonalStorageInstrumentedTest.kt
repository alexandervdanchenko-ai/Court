package ru.danchenko.courtmonitor.personal

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.io.File
import java.security.KeyStore
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.PersonalReaderCursor
import ru.danchenko.courtmonitor.core.PersonalReaderRecord
import ru.danchenko.courtmonitor.core.PersonalReadException

@RunWith(AndroidJUnit4::class)
class PersonalStorageInstrumentedTest {
    @Test fun dedicatedKeystoreAtomicRecordAndDisconnect() {
        val ctx=ApplicationProvider.getApplicationContext<Context>()
        val store=personalStore(ctx)
        store.disconnect()
        val path=File(ctx.noBackupFilesDir,"personal-v3/reader.bin")
        val unrelated=File(ctx.noBackupFilesDir,"personal-unrelated-test-marker")
        val seed="synthetic-pair-code-only"
        val cursor=PersonalReaderCursor(9,"aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee","a".repeat(64),1800000000)
        unrelated.writeText("retain")
        try {
            store.save(PersonalReaderRecord(seed,cursor))
            val ciphertext=path.readBytes()
            assertFalse(String(ciphertext,Charsets.UTF_8).contains(seed))
            val restored=personalStore(ctx).load()
            assertEquals(seed,restored!!.code)
            assertEquals(cursor,restored.cursor)
            ciphertext[ciphertext.lastIndex]=(ciphertext.last().toInt() xor 1).toByte()
            path.writeBytes(ciphertext)
            try { personalStore(ctx).load();fail("tampered record must not reinitialize") }
            catch(_:PersonalReadException) { }
            assertTrue(path.exists())
            store.disconnect()
            assertFalse(path.exists())
            val keyStore=KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            assertFalse(keyStore.containsAlias("courtmonitor.personal.v3.reader"))
            assertNull(personalStore(ctx).load())
            assertEquals("retain",unrelated.readText())
        } finally {
            store.disconnect()
            unrelated.delete()
        }
    }
}
