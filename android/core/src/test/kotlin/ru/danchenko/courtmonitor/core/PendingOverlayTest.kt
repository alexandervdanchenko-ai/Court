package ru.danchenko.courtmonitor.core

import java.io.IOException
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PendingOverlayTest {
    private val key = SyncKey(ByteArray(32) { 21 })

    @Test
    fun `encrypted edit survives restart and relay ack without premature pruning`() {
        val outbox = RelayOutbox(MemoryStorage(), NODE)
        val storage = MemoryStorage()
        val pending = PendingOverlayStore(storage, NODE, key)
        val queued = pending.enqueueEdit(
            outbox, "cases", "case-secret", buildJsonObject { put("notes", "тайна дела") },
        )
        val packet = outbox.packet()!!
        outbox.acknowledge(packet.id, 1)

        assertEquals(0, outbox.count())
        assertEquals(1, pending.count())
        val raw = String(storage.blob!!, Charsets.ISO_8859_1)
        assertFalse(raw.contains("case-secret"))
        assertFalse(raw.contains("тайна дела"))
        val restored = PendingOverlayStore(storage, NODE, key)
        val presented = restored.present(verified(base()))
        assertEquals("тайна дела", presented.snapshot.cases.single().notes)
        assertEquals(1, restored.count())

        val confirmed = base().copy(
            snapshotSeq = 2,
            generatedUtc = 1_798_000_001_000,
            relayPeers = mapOf(NODE to queued.q),
        )
        assertEquals(1, restored.prune(verified(confirmed)))
        assertEquals(0, restored.count())
        assertEquals("исходная заметка", restored.present(verified(confirmed)).snapshot.cases.single().notes)
        assertEquals(0, PendingOverlayStore(storage, NODE, key).count())
    }

    @Test
    fun `plan deadline writ and command project after restore and prune by snapshot`() {
        val outbox = RelayOutbox(MemoryStorage(), NODE)
        val storage = MemoryStorage()
        val pending = PendingOverlayStore(storage, NODE, key)
        pending.enqueueEdit(
            outbox, "hearing_plan", "plan-new",
            buildJsonObject {
                put("kind", "заседание")
                put("text", "подготовить позицию")
                put("due", "2026-12-30")
            },
            caseGid = "case-1",
        )
        pending.enqueueEdit(
            outbox, "deadlines", "deadline-1", buildJsonObject { put("done", 1) }, caseGid = "case-1",
        )
        val lastJournal = pending.enqueueEdit(
            outbox, "writs", "writ-new",
            buildJsonObject {
                put("kind", "исполнительный лист")
                put("number", "ФС-123")
                put("request_way", "ЭЦП")
            },
            caseGid = "case-1",
        )
        pending.enqueueCommand(outbox, "cmd-overlay", "check_all", "{}")
        val restored = PendingOverlayStore(storage, NODE, key)
        val presented = restored.present(verified(richBase())).snapshot
        val case = presented.cases.single()
        assertEquals("подготовить позицию", case.plan!!.single().text)
        assertEquals("телефон", case.plan!!.single().source)
        assertTrue(case.deadlines!!.single().done!!)
        assertEquals("ФС-123", case.writs!!.single().number)
        assertEquals("ЭЦП", case.writs!!.single().way)
        assertEquals("отправлена", presented.commands!!.single().status)
        assertEquals("ждёт компьютера", presented.commands!!.single().result)
        assertEquals(4, restored.count())

        val confirmed = richBase().copy(
            snapshotSeq = 2,
            generatedUtc = 1_798_000_001_000,
            relayPeers = mapOf(NODE to lastJournal.q),
            commands = listOf(MobileSnapshot.Command(g = "cmd-overlay", status = "done")),
        )
        assertEquals(4, restored.prune(verified(confirmed)))
        assertEquals(0, restored.count())
        assertEquals("done", restored.present(verified(confirmed)).snapshot.commands!!.single().status)
    }

    @Test
    fun `failed overlay write retains state and outbox entries recover atomically`() {
        val outbox = RelayOutbox(MemoryStorage(), NODE)
        val storage = MemoryStorage()
        val pending = PendingOverlayStore(storage, NODE, key)
        pending.enqueueEdit(outbox, "cases", "case-1", buildJsonObject { put("status", "first") })
        val before = storage.blob!!.copyOf()
        storage.failNextWrite = true

        assertThrows(CoreException::class.java) {
            pending.enqueueEdit(outbox, "cases", "case-1", buildJsonObject { put("status", "second") })
        }
        assertEquals(2, outbox.count())
        assertArrayEquals(before, storage.blob)
        val restored = PendingOverlayStore(storage, NODE, key)
        assertEquals(1, restored.count())
        assertEquals(1, restored.reconcile(outbox.entries()))
        assertEquals(2, restored.count())
        assertEquals(2, PendingOverlayStore(storage, NODE, key).count())

        assertThrows(CoreException::class.java) {
            PendingOverlayStore(storage, NODE, SyncKey(ByteArray(32) { 22 }))
        }
        val tampered = storage.blob!!.copyOf()
        tampered[tampered.lastIndex] = (tampered.last().toInt() xor 1).toByte()
        storage.blob = tampered
        assertThrows(CoreException::class.java) { PendingOverlayStore(storage, NODE, key) }
        assertArrayEquals(tampered, storage.blob)
    }

    @Test
    fun `conflicting author positions and foreign node fail without replacing overlay`() {
        val firstOutbox = RelayOutbox(MemoryStorage(), NODE)
        val storage = MemoryStorage()
        val pending = PendingOverlayStore(storage, NODE, key)
        pending.enqueueEdit(firstOutbox, "cases", "case-1", buildJsonObject { put("status", "one") })
        val before = storage.blob!!.copyOf()
        val splitBrain = RelayOutbox(MemoryStorage(), NODE)

        assertThrows(CoreException::class.java) {
            pending.enqueueEdit(splitBrain, "cases", "case-2", buildJsonObject { put("status", "two") })
        }
        assertArrayEquals(before, storage.blob)
        assertEquals(1, pending.count())
        val foreign = RelayOutbox(MemoryStorage(), "android-other")
        assertThrows(CoreException::class.java) {
            pending.enqueueEdit(foreign, "cases", "case-3", buildJsonObject { put("status", "foreign") })
        }
        assertArrayEquals(before, storage.blob)

        pending.reset()
        assertEquals(0, pending.count())
        assertEquals(2, firstOutbox.nextQ())
        assertEquals(0, PendingOverlayStore(storage, NODE, key).count())
    }

    private fun base(): MobileSnapshot = MobileSnapshot(
        v = 2,
        generated = "23.12.2026 12:00",
        node = "pc-pending",
        cases = listOf(MobileSnapshot.CaseRecord(g = "case-secret", notes = "исходная заметка")),
        snapshotSeq = 1,
        generatedUtc = 1_798_000_000_000,
    )

    private fun richBase(): MobileSnapshot = MobileSnapshot(
        v = 2,
        generated = "23.12.2026 12:00",
        node = "pc-pending",
        cases = listOf(MobileSnapshot.CaseRecord(
            g = "case-1",
            deadlines = listOf(MobileSnapshot.Deadline(g = "deadline-1", done = false)),
            plan = emptyList(),
            writs = emptyList(),
        )),
        commands = emptyList(),
        snapshotSeq = 1,
        generatedUtc = 1_798_000_000_000,
    )

    private fun verified(snapshot: MobileSnapshot): VerifiedSnapshot =
        VerifiedSnapshot(snapshot, SnapshotPolicy.stamp(snapshot, snapshot.node!!))

    private class MemoryStorage : BlobStorage {
        var blob: ByteArray? = null
        var failNextWrite = false
        override fun read(): ByteArray? = blob?.copyOf()
        override fun write(blob: ByteArray) {
            if (failNextWrite) {
                failNextWrite = false
                throw IOException("simulated pending write failure")
            }
            this.blob = blob.copyOf()
        }
    }

    companion object {
        private const val NODE = "android-pending"
    }
}
