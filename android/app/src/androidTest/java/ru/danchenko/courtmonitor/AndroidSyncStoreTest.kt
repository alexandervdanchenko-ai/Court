package ru.danchenko.courtmonitor

import android.content.Context
import android.util.AtomicFile
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import java.io.File
import java.util.UUID
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.MobileSnapshot
import ru.danchenko.courtmonitor.core.RelayOutbox
import ru.danchenko.courtmonitor.core.SnapshotPolicy
import ru.danchenko.courtmonitor.core.SnapshotStamp
import ru.danchenko.courtmonitor.core.SyncKey
import ru.danchenko.courtmonitor.core.VerifiedSnapshot

@RunWith(AndroidJUnit4::class)
class AndroidSyncStoreTest {
    private lateinit var context: Context
    private lateinit var root: File
    private val key = SyncKey(ByteArray(32) { it.toByte() })

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        root = File(context.noBackupFilesDir, "instrumented-sync/${UUID.randomUUID()}")
    }

    @After
    fun tearDown() {
        root.deleteRecursively()
    }

    @Test
    fun atomicOutboxRestoresSamePacketAndAuthorCounters() {
        val file = File(root, "outbox.json")
        val first = AndroidSyncStoreFactory.createOutboxAt(file, NODE)
        first.enqueueEdit("cases", "case-secret", buildJsonObject { put("notes", "тайна дела") }, key = key)
        val frozen = first.packet()!!
        first.enqueueEdit("cases", "case-2", buildJsonObject { put("status", "done") }, key = key)

        val restored = AndroidSyncStoreFactory.createOutboxAt(file, NODE)
        val retry = restored.packet()!!
        assertEquals(frozen.id, retry.id)
        assertEquals(frozen.entry, retry.entry)
        assertEquals(frozen.baseSeq, retry.baseSeq)
        assertArrayEquals(frozen.body, retry.body)
        assertFalse(String(file.readBytes(), Charsets.UTF_8).contains("тайна дела"))
        assertFalse(String(file.readBytes(), Charsets.UTF_8).contains("case-secret"))

        restored.acknowledge(retry.id, 1)
        assertEquals(1, restored.baseSeq())
        assertEquals(2, restored.packet()!!.entry.q)
        restored.reset()
        val afterReset = AndroidSyncStoreFactory.createOutboxAt(file, NODE)
        assertEquals(1, afterReset.baseSeq())
        assertEquals(3, afterReset.nextQ())
        assertEquals(0, afterReset.count())
        assertNull(afterReset.activePacket())
    }

    @Test
    fun atomicProgressRestoresPerAuthorCursorsAndRejectsRollback() {
        val file = File(root, "progress.json")
        val progress = AndroidSyncStoreFactory.createProgressAt(file)
        assertTrue(progress.recordApplied(SnapshotStamp("pc-a", 5, 1_700_000_000_000), viaWifi = true))
        assertTrue(progress.recordApplied(SnapshotStamp("pc-b", 2, 1_700_000_000_100)))

        val restored = AndroidSyncStoreFactory.createProgressAt(file)
        assertEquals(5, restored.highWater("pc-a"))
        assertEquals(2, restored.highWater("pc-b"))
        assertEquals(5, restored.wifiAfter("pc-a"))
        assertEquals(0, restored.wifiAfter("pc-b"))
        assertFalse(restored.recordApplied(SnapshotStamp("pc-a", 5, 1_700_000_000_001), viaWifi = true))
        assertEquals(5, AndroidSyncStoreFactory.createProgressAt(file).highWater("pc-a"))
        assertTrue(AtomicFile(file).baseFile.isFile)
    }

    @Test
    fun atomicEncryptedSnapshotRestoresAcrossInstancesAndRejectsRollback() {
        val file = File(root, "encrypted-progress.json")
        val snapshot = MobileSnapshot(
            v = 2,
            generated = "23.12.2026 12:00",
            node = "pc-a",
            nodeName = "Зашифрованный ПК",
            cases = listOf(MobileSnapshot.CaseRecord(
                g = "case-secret", number = "А40-12345/2026", notes = "секретные сведения дела",
            )),
            snapshotSeq = 7,
            generatedUtc = 1_798_000_000_000,
        )
        val progress = AndroidSyncStoreFactory.createProgressAt(file, key)
        assertTrue(progress.apply(snapshot, viaWifi = true))
        val encrypted = file.readBytes()
        val raw = String(encrypted, Charsets.ISO_8859_1)
        assertFalse(raw.contains("Зашифрованный ПК"))
        assertFalse(raw.contains("секретные сведения дела"))
        assertFalse(raw.contains("case-secret"))

        val restored = AndroidSyncStoreFactory.createProgressAt(file, key)
        assertEquals(7, restored.highWater("pc-a"))
        assertEquals(7, restored.wifiAfter("pc-a"))
        assertEquals("Зашифрованный ПК", restored.applied()!!.snapshot.nodeName)
        assertEquals("А40-12345/2026", restored.applied()!!.snapshot.cases.single().number)
        assertFalse(restored.apply(snapshot.copy(generatedUtc = 1_798_000_000_001), viaWifi = true))
        assertFalse(restored.apply(snapshot.copy(snapshotSeq = 6, generatedUtc = 1_798_000_000_002), viaWifi = true))
        assertArrayEquals(encrypted, file.readBytes())
        assertEquals(7, AndroidSyncStoreFactory.createProgressAt(file, key).applied()!!.stamp.sequence)
    }

    @Test
    fun atomicPendingOverlaySurvivesAckAndRestoresEncrypted() {
        val outbox = AndroidSyncStoreFactory.createOutboxAt(File(root, "pending-outbox.json"), NODE)
        val file = File(root, "pending.json")
        val pending = AndroidSyncStoreFactory.createPendingAt(file, NODE, key)
        val queued = pending.enqueueEdit(
            outbox, "cases", "case-secret", buildJsonObject { put("notes", "тайна pending") },
        )
        val packet = outbox.packet()!!
        outbox.acknowledge(packet.id, 1)

        assertEquals(0, outbox.count())
        assertEquals(1, pending.count())
        val raw = String(file.readBytes(), Charsets.ISO_8859_1)
        assertFalse(raw.contains("case-secret"))
        assertFalse(raw.contains("тайна pending"))
        assertTrue(AtomicFile(file).baseFile.isFile)

        val base = MobileSnapshot(
            v = 2,
            generated = "23.12.2026 12:00",
            node = "pc-a",
            cases = listOf(MobileSnapshot.CaseRecord(g = "case-secret", notes = "исходная заметка")),
            snapshotSeq = 7,
            generatedUtc = 1_798_000_000_000,
        )
        val restored = AndroidSyncStoreFactory.createPendingAt(file, NODE, key)
        val verified = VerifiedSnapshot(base, SnapshotPolicy.stamp(base, "pc-a"))
        assertEquals("тайна pending", restored.present(verified).snapshot.cases.single().notes)
        assertEquals(1, restored.count())

        val confirmed = base.copy(
            snapshotSeq = 8,
            generatedUtc = 1_798_000_001_000,
            relayPeers = mapOf(NODE to queued.q),
        )
        val confirmedVerified = VerifiedSnapshot(confirmed, SnapshotPolicy.stamp(confirmed, "pc-a"))
        assertEquals(1, restored.prune(confirmedVerified))
        assertEquals(0, restored.count())
        assertEquals("исходная заметка", restored.present(confirmedVerified).snapshot.cases.single().notes)
        assertEquals(0, AndroidSyncStoreFactory.createPendingAt(file, NODE, key).count())
    }

    companion object {
        private const val NODE = "android-instrumented"
    }
}
