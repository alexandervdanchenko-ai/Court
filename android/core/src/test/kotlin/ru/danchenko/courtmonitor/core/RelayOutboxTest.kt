package ru.danchenko.courtmonitor.core

import java.io.IOException
import java.util.Base64
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class RelayOutboxTest {
    private val key = SyncKey(ByteArray(32) { it.toByte() })
    private val fixedTime = { 1_791_192_000_123L }

    @Test
    fun `packet survives restart byte for byte and later edits do not mutate it`() {
        val storage = MemoryStorage()
        val outbox = outbox(storage)
        val first = outbox.enqueueEdit(
            "cases", "case-secret-1", buildJsonObject { put("notes", "секретные сведения") }, key = key,
        )
        val frozen = outbox.packet()!!
        val second = outbox.enqueueEdit("cases", "case-2", buildJsonObject { put("status", "done") }, key = key)

        assertEquals(1, first.q)
        assertEquals(2, second.q)
        assertEquals(frozen, outbox.packet())
        val restored = outbox(storage)
        val retry = restored.packet()!!
        assertEquals(frozen.id, retry.id)
        assertEquals(frozen.baseSeq, retry.baseSeq)
        assertEquals(frozen.entry, retry.entry)
        assertEquals(frozen.idempotencyKey, retry.idempotencyKey)
        assertArrayEquals(frozen.body, retry.body)
        assertTrue(String(retry.body, Charsets.UTF_8).startsWith("{\"base_seq\":0,\"entries\":"))

        val body = Json.parseToJsonElement(String(retry.body, Charsets.UTF_8)).jsonObject
        assertEquals(NODE, body["node_id"]!!.jsonPrimitive.content)
        assertEquals(0, body["base_seq"]!!.jsonPrimitive.long)
        assertEquals(first.eid, body["entries"]!!.jsonArray.single().jsonObject["entry_id"]!!.jsonPrimitive.content)
        val clear = key.readJournalLine(first.data)
        assertEquals(first.q, clear["q"]!!.jsonPrimitive.long)
        assertEquals(first.eid, clear["eid"]!!.jsonPrimitive.content)
        assertEquals(NODE, clear["n"]!!.jsonPrimitive.content)
        assertEquals("секретные сведения", clear["v"]!!.jsonObject["notes"]!!.jsonPrimitive.content)

        val disk = String(storage.blob!!, Charsets.UTF_8)
        assertTrue(disk.contains(Base64.getEncoder().encodeToString(frozen.body)))
        assertFalse(disk.contains("секретные сведения"))
        assertFalse(disk.contains("case-secret-1"))
    }

    @Test
    fun `journal acknowledgement advances base and next packet keeps q sequence`() {
        val storage = MemoryStorage()
        val outbox = outbox(storage)
        outbox.enqueueEdit("cases", "c1", buildJsonObject { put("status", "new") }, key = key)
        outbox.enqueueEdit("cases", "c2", buildJsonObject { put("status", "done") }, key = key)
        val first = outbox.packet()!!
        val before = storage.blob!!.copyOf()

        assertThrows(CoreException::class.java) { outbox.acknowledge("wrong", 1) }
        assertThrows(CoreException::class.java) { outbox.acknowledge(first.id, -1) }
        assertArrayEquals(before, storage.blob)
        assertEquals(first, outbox.activePacket())

        outbox.acknowledge(first.id, 1)
        assertEquals(1, outbox.count())
        assertEquals(1, outbox.baseSeq())
        assertNull(outbox.activePacket())
        val next = outbox.packet()!!
        assertEquals(2, next.entry.q)
        assertEquals(1, next.baseSeq)
        assertNotEquals(first.id, next.id)
        assertEquals(3, outbox(storage).nextQ())
    }

    @Test
    fun `command does not consume journal q or advance base seq in mixed order`() {
        val storage = MemoryStorage()
        val outbox = outbox(storage)
        outbox.enqueueEdit("cases", "c1", buildJsonObject { put("status", "new") }, key = key)
        outbox.acknowledge(outbox.packet()!!.id, 1)
        val commandId = newGid()
        val command = outbox.enqueueCommand(commandId, "check_all", "{}", key)
        val second = outbox.enqueueEdit("cases", "c2", buildJsonObject { put("status", "done") }, key = key)

        assertEquals(0, command.q)
        assertEquals(2, second.q)
        assertEquals(3, outbox.nextQ())
        val packet = outbox.packet()!!
        assertEquals(RelayPacketKind.COMMAND, packet.kind)
        assertEquals(1, packet.baseSeq)
        assertEquals(commandId, packet.idempotencyKey)
        val body = Json.parseToJsonElement(String(packet.body, Charsets.UTF_8)).jsonObject
        assertEquals(commandId, body["command_id"]!!.jsonPrimitive.content)
        assertFalse("base_seq" in body)
        assertFalse("entries" in body)
        val clear = key.readJournalLine(command.data)
        assertEquals("remote_commands", clear["t"]!!.jsonPrimitive.content)
        assertEquals(commandId, clear["g"]!!.jsonPrimitive.content)
        assertEquals(0, clear["q"]!!.jsonPrimitive.long)
        assertEquals("05.10.2026 13:40", clear["v"]!!.jsonObject["created_at"]!!.jsonPrimitive.content)
        assertEquals("Android", clear["v"]!!.jsonObject["origin"]!!.jsonPrimitive.content)
        assertFalse(String(storage.blob!!, Charsets.UTF_8).contains("check_all"))

        val restored = outbox(storage)
        assertArrayEquals(packet.body, restored.packet()!!.body)
        restored.acknowledge(packet.id, 77)
        assertEquals(1, restored.baseSeq())
        val next = restored.packet()!!
        assertEquals(RelayPacketKind.JOURNAL, next.kind)
        assertEquals(second.eid, next.entry.eid)
        assertEquals(1, next.baseSeq)
    }

    @Test
    fun `reset clears sealed records but preserves counters and monotonic timestamp`() {
        val storage = MemoryStorage()
        val outbox = outbox(storage)
        outbox.enqueueEdit("cases", "c1", buildJsonObject { put("notes", "one") }, key = key)
        outbox.acknowledge(outbox.packet()!!.id, 1)
        val second = outbox.enqueueEdit("cases", "c2", buildJsonObject { put("notes", "two") }, key = key)
        outbox.packet()

        outbox.reset()
        assertEquals(0, outbox.count())
        assertNull(outbox.activePacket())
        assertEquals(1, outbox.baseSeq())
        assertEquals(3, outbox.nextQ())
        val restored = RelayOutbox(storage, NODE) { 1 }
        assertEquals(1, restored.baseSeq())
        val next = restored.enqueueEdit("cases", "c3", buildJsonObject { put("notes", "three") }, key = key)
        assertEquals(3, next.q)
        assertEquals(second.ts + 1, next.ts)
    }

    @Test
    fun `corrupt json or active packet fails closed without overwriting state`() {
        val storage = MemoryStorage()
        val outbox = outbox(storage)
        outbox.enqueueEdit("cases", "c1", buildJsonObject { put("notes", "one") }, key = key)
        val packet = outbox.packet()!!
        val valid = storage.blob!!.copyOf()

        storage.blob = "{".toByteArray()
        assertThrows(CoreException::class.java) { outbox(storage) }
        assertArrayEquals("{".toByteArray(), storage.blob)

        storage.blob = valid
        val tampered = String(storage.blob!!, Charsets.UTF_8).replace(
            packet.id, "00000000-0000-0000-0000-000000000000",
        ).toByteArray()
        storage.blob = tampered
        assertThrows(CoreException::class.java) { outbox(storage) }
        assertArrayEquals(tampered, storage.blob)
    }

    @Test
    fun `failed atomic writes retain previous queue counters and packet`() {
        val storage = MemoryStorage()
        val outbox = outbox(storage)
        outbox.enqueueEdit("cases", "c1", buildJsonObject { put("notes", "one") }, key = key)
        storage.failNextWrite = true
        assertThrows(CoreException::class.java) { outbox.packet() }
        assertNull(outbox.activePacket())
        assertEquals(1, outbox.count())

        val packet = outbox.packet()!!
        val before = storage.blob!!.copyOf()
        storage.failNextWrite = true
        assertThrows(CoreException::class.java) {
            outbox.enqueueEdit("cases", "c2", buildJsonObject { put("notes", "two") }, key = key)
        }
        assertArrayEquals(before, storage.blob)
        assertEquals(1, outbox.count())
        assertEquals(2, outbox.nextQ())
        assertEquals(packet, outbox.packet())

        storage.failNextWrite = true
        assertThrows(CoreException::class.java) { outbox.acknowledge(packet.id, 1) }
        assertEquals(packet, outbox.activePacket())
        storage.failNextWrite = true
        assertThrows(CoreException::class.java) { outbox.reset() }
        assertEquals(packet, outbox.activePacket())
        val next = outbox.enqueueEdit("cases", "c2", buildJsonObject { put("notes", "two") }, key = key)
        assertEquals(2, next.q)
    }

    @Test
    fun `invalid records and oversized state are rejected before persistence`() {
        val storage = MemoryStorage()
        val outbox = outbox(storage)
        assertThrows(CoreException::class.java) {
            outbox.enqueueEdit("", "c1", buildJsonObject { }, key = key)
        }
        assertThrows(CoreException::class.java) {
            outbox.enqueueEdit("cases", "", buildJsonObject { }, key = key)
        }
        assertThrows(CoreException::class.java) { outbox.enqueueCommand("bad/id", "check", "{}", key) }
        assertThrows(CoreException::class.java) { outbox.enqueueCommand("a".repeat(81), "check", "{}", key) }
        assertNull(storage.blob)
        storage.blob = ByteArray(RelayOutbox.MAX_STATE_BYTES + 1)
        assertThrows(CoreException::class.java) { outbox(storage) }
    }

    @Test
    fun `progress is per author persistent and rejects equal or older snapshots`() {
        val storage = MemoryStorage()
        val progress = SyncProgressStore(storage)
        val a5 = SnapshotStamp("pc-a", 5, 1_700_000_000_000)
        val b2 = SnapshotStamp("pc-b", 2, 1_700_000_000_100)
        assertTrue(progress.recordApplied(a5, viaWifi = true))
        assertTrue(progress.recordApplied(b2))
        val before = storage.blob!!.copyOf()

        assertFalse(progress.recordApplied(a5, viaWifi = true))
        assertFalse(progress.recordApplied(SnapshotStamp("pc-a", 4, 1_800_000_000_000), viaWifi = true))
        assertArrayEquals(before, storage.blob)
        assertEquals(5, progress.highWater("pc-a"))
        assertEquals(2, progress.highWater("pc-b"))
        assertEquals(5, progress.wifiAfter("pc-a"))
        assertEquals(0, progress.wifiAfter("pc-b"))

        val restored = SyncProgressStore(storage)
        assertEquals(mapOf("pc-a" to 5L, "pc-b" to 2L), restored.highWater())
        assertEquals(mapOf("pc-a" to 5L), restored.wifiAfter())
        assertTrue(restored.recordApplied(SnapshotStamp("pc-a", 6, 1_600_000_000_000)))
        assertEquals(5, restored.wifiAfter("pc-a"))
        assertTrue(restored.recordApplied(SnapshotStamp("pc-a", 7, 1_600_000_000_001), viaWifi = true))
        assertEquals(7, restored.wifiAfter("pc-a"))
    }

    @Test
    fun `progress failed write preserves previous cursors`() {
        val storage = MemoryStorage()
        val progress = SyncProgressStore(storage)
        progress.recordApplied(SnapshotStamp("pc-a", 5, 1_700_000_000_000), viaWifi = true)
        val before = storage.blob!!.copyOf()
        storage.failNextWrite = true

        assertThrows(CoreException::class.java) {
            progress.recordApplied(SnapshotStamp("pc-a", 6, 1_700_000_000_001))
        }
        assertArrayEquals(before, storage.blob)
        assertEquals(5, progress.highWater("pc-a"))
        assertEquals(5, SyncProgressStore(storage).wifiAfter("pc-a"))
    }

    @Test
    fun `invalid progress stamps and corrupt state fail closed`() {
        val storage = MemoryStorage()
        val progress = SyncProgressStore(storage)
        for (stamp in listOf(
            SnapshotStamp("../escape", 1, 1),
            SnapshotStamp("pc-a", 0, 1),
            SnapshotStamp("pc-a", 1, 0),
        )) {
            assertThrows(CoreException::class.java) { progress.recordApplied(stamp) }
        }
        assertNull(storage.blob)

        storage.blob = """{"high_water":{"pc-a":5},"v":1,"wifi_after":{"pc-a":6}}""".toByteArray()
        assertThrows(CoreException::class.java) { SyncProgressStore(storage) }
        storage.blob = "not-json".toByteArray()
        assertThrows(CoreException::class.java) { SyncProgressStore(storage) }
        assertArrayEquals("not-json".toByteArray(), storage.blob)
    }

    private fun outbox(storage: MemoryStorage): RelayOutbox = RelayOutbox(storage, NODE, fixedTime)

    private class MemoryStorage : BlobStorage {
        var blob: ByteArray? = null
        var failNextWrite = false

        override fun read(): ByteArray? = blob?.copyOf()

        override fun write(blob: ByteArray) {
            if (failNextWrite) {
                failNextWrite = false
                throw IOException("simulated write failure")
            }
            this.blob = blob.copyOf()
        }
    }

    companion object {
        private const val NODE = "android-test"
    }
}
