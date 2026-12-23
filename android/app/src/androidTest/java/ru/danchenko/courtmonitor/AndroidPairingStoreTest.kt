package ru.danchenko.courtmonitor

import android.content.Context
import android.util.AtomicFile
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.io.File
import java.security.KeyStore
import java.util.UUID
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.CoreException
import ru.danchenko.courtmonitor.core.EncryptedPairingStore
import ru.danchenko.courtmonitor.core.PairInfo
import ru.danchenko.courtmonitor.core.SnapshotStamp
import ru.danchenko.courtmonitor.core.SyncKey

@RunWith(AndroidJUnit4::class)
class AndroidPairingStoreTest {
    private lateinit var context: Context
    private lateinit var file: File
    private lateinit var alias: String
    private val aliases = mutableListOf<String>()
    private val encodedKey = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
    private val wifiToken = "wifi-pair-token-" + "z".repeat(40)

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        alias = "pairing-test-${UUID.randomUUID()}"
        aliases.add(alias)
        file = File(context.noBackupFilesDir, "instrumented-pairing/$alias.bin")
    }

    @After
    fun tearDown() {
        AtomicFile(file).delete()
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        aliases.forEach(keyStore::deleteEntry)
    }

    @Test
    fun realKeystorePersistsEncryptedPairingAcrossInstances() {
        val identity = store().loadOrCreate()
        store().savePairing(PairInfo.parse(fullPairCode()), wifiToken)
        val restored = store().load()!!

        assertEquals(identity.installId, restored.installId)
        assertEquals(identity.nodeId, restored.nodeId)
        assertArrayEquals(ByteArray(32) { it.toByte() }, restored.firmKey()!!.raw)
        assertEquals("activation-secret", restored.activationKey)
        assertEquals(wifiToken, restored.wifiPairToken)
        assertEquals("pc-node", restored.wifi!!.pcNode)
        assertTrue(file.isFile)
        val disk = String(file.readBytes(), Charsets.ISO_8859_1)
        for (secret in listOf(encodedKey, "activation-secret", wifiToken, "gist-secret", oneTimeCode())) {
            assertFalse(disk.contains(secret))
        }
    }

    @Test
    fun wrongKeyAndTamperingFailClosed() {
        val store = store()
        store.savePairing(PairInfo.parse(fullPairCode()), wifiToken)
        val otherAlias = "pairing-test-${UUID.randomUUID()}"
        aliases.add(otherAlias)
        assertThrows(CoreException::class.java) {
            AndroidKeystorePairingCipher(otherAlias).open(file.readBytes())
        }

        val tampered = file.readBytes()
        tampered[tampered.lastIndex] = (tampered.last().toInt() xor 1).toByte()
        file.writeBytes(tampered)
        assertThrows(CoreException::class.java) { store.load() }
        assertThrows(CoreException::class.java) { store.reset() }
        assertArrayEquals(tampered, file.readBytes())
    }

    @Test
    fun resetKeepsOnlyTechnicalIdentity() {
        val store = store()
        val paired = store.savePairing(PairInfo.parse(fullPairCode()), wifiToken)
        val reset = store.reset()
        val restored = store().load()!!

        assertEquals(paired.installId, reset.installId)
        assertNotEquals(paired.nodeId, reset.nodeId)
        assertEquals(reset.installId, restored.installId)
        assertEquals(reset.nodeId, restored.nodeId)
        assertFalse(restored.isPaired)
        assertNull(restored.firmKey())
        assertNull(restored.activationKey)
        assertNull(restored.wifiPairToken)
    }

    @Test
    fun resetRotatesNodeAndIsolatesOutboxPendingProgress() {
        val paired = store().savePairing(PairInfo.parse(fullPairCode()), wifiToken)
        val oldKey = paired.firmKey()!!
        val oldOutbox = AndroidSyncStoreFactory.outbox(context, paired.nodeId)
        val oldPending = AndroidSyncStoreFactory.pending(context, paired.nodeId, oldKey)
        oldPending.enqueueEdit(
            oldOutbox,
            "cases",
            "case-old",
            buildJsonObject { put("notes", "сведения старого подключения") },
        )
        val oldProgress = AndroidSyncStoreFactory.progress(context, paired.nodeId, oldKey)
        assertTrue(oldProgress.recordApplied(SnapshotStamp("pc-old", 4, 1_700_000_000_000)))

        val reset = store().reset()
        val newKey = SyncKey(ByteArray(32) { (it + 1).toByte() })
        val newOutbox = AndroidSyncStoreFactory.outbox(context, reset.nodeId)
        val newPending = AndroidSyncStoreFactory.pending(context, reset.nodeId, newKey)
        val newProgress = AndroidSyncStoreFactory.progress(context, reset.nodeId, newKey)

        assertNotEquals(paired.nodeId, reset.nodeId)
        assertEquals(0, newOutbox.count())
        assertEquals(0, newPending.count())
        assertEquals(0, newProgress.highWater("pc-old"))
        assertNull(newProgress.applied())
        assertFalse(File(context.noBackupFilesDir, "sync/${reset.nodeId}/progress-v1.json").exists())
        assertTrue(File(context.noBackupFilesDir, "sync/${paired.nodeId}/progress-v1.json").isFile)

        assertEquals(1, AndroidSyncStoreFactory.outbox(context, paired.nodeId).count())
        assertEquals(1, AndroidSyncStoreFactory.pending(context, paired.nodeId, oldKey).count())
        assertEquals(4, AndroidSyncStoreFactory.progress(context, paired.nodeId, oldKey).highWater("pc-old"))

        File(context.noBackupFilesDir, "sync/${paired.nodeId}").deleteRecursively()
        File(context.noBackupFilesDir, "sync/${reset.nodeId}").deleteRecursively()
    }

    private fun store(): EncryptedPairingStore = AndroidPairingStoreFactory.createAt(file, alias)

    private fun fullPairCode(): String = "courtmon://pair?v=2&k=$encodedKey" +
        "&r=https%3A%2F%2Frelay.example%3A8443%2Froot&a=activation-secret" +
        "&h=https%3A%2F%2F192.168.1.20%3A47651&o=${oneTimeCode()}&fp=${"ab".repeat(32)}&n=pc-node" +
        "&tg=123456789&g=legacy-gist&t=gist-secret"

    private fun oneTimeCode(): String = "00112233445566778899aabbccddeeff"
}
