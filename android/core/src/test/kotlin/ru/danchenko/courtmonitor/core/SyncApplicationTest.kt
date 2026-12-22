package ru.danchenko.courtmonitor.core

import java.io.IOException
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class SyncApplicationTest {
    private val key = firmKey()

    @Test
    fun `encrypted snapshot and both cursors survive store recreation atomically`() {
        val storage = MemoryStorage()
        val progress = SyncProgressStore(storage, key)
        assertTrue(progress.apply(snapshot(), viaWifi = true))
        val disk = storage.bytes!!.copyOf()
        assertFalse(String(disk, Charsets.ISO_8859_1).contains("Fixture PC"))
        assertFalse(String(disk, Charsets.ISO_8859_1).contains("pc-fixture"))

        val restored = SyncProgressStore(storage, key)
        assertEquals(7, restored.highWater("pc-fixture"))
        assertEquals(7, restored.wifiAfter("pc-fixture"))
        assertEquals("Fixture PC", restored.applied()!!.snapshot.nodeName)
        assertEquals(7, restored.applied()!!.stamp.sequence)
        assertFalse(restored.apply(snapshot(), viaWifi = true))
        assertArrayEquals(disk, storage.bytes)
    }

    @Test
    fun `failed apply write retains previous snapshot and both cursors`() {
        val storage = MemoryStorage()
        val progress = SyncProgressStore(storage, key)
        progress.apply(snapshot(), viaWifi = true)
        val before = storage.bytes!!.copyOf()
        storage.failNextWrite = true

        assertThrows(CoreException::class.java) {
            progress.apply(snapshot().copy(snapshotSeq = 8, generatedUtc = 1_767_225_601_000), viaWifi = true)
        }
        assertArrayEquals(before, storage.bytes)
        assertEquals(7, progress.highWater("pc-fixture"))
        assertEquals(7, progress.wifiAfter("pc-fixture"))
        assertEquals(7, progress.applied()!!.stamp.sequence)
        assertEquals(7, SyncProgressStore(storage, key).applied()!!.stamp.sequence)
    }

    @Test
    fun `wrong key tampering and unencrypted applied state fail closed`() {
        val storage = MemoryStorage()
        SyncProgressStore(storage, key).apply(snapshot(), viaWifi = true)
        val valid = storage.bytes!!.copyOf()
        assertThrows(CoreException::class.java) {
            SyncProgressStore(storage, SyncKey(ByteArray(32) { 31 }))
        }
        assertArrayEquals(valid, storage.bytes)

        storage.bytes = valid.copyOf().also { it[it.lastIndex] = (it.last().toInt() xor 1).toByte() }
        val tampered = storage.bytes!!.copyOf()
        assertThrows(CoreException::class.java) { SyncProgressStore(storage, key) }
        assertArrayEquals(tampered, storage.bytes)

        val raw = MemoryStorage()
        raw.bytes = key.open(valid)
        assertThrows(CoreException::class.java) { SyncProgressStore(raw) }
        assertArrayEquals(key.open(valid), raw.bytes)
    }

    @Test
    fun `freshest selection and per author anti rollback are preserved`() {
        val progress = SyncProgressStore(MemoryStorage(), key)
        assertTrue(progress.apply(snapshot()))
        assertTrue(progress.apply(snapshot().copy(
            node = "pc-other", nodeName = "Other PC", snapshotSeq = 5, generatedUtc = 1_767_225_601_000,
        )))
        assertEquals("pc-other", progress.applied()!!.stamp.nodeId)
        assertEquals(7, progress.highWater("pc-fixture"))

        assertFalse(progress.apply(snapshot().copy(snapshotSeq = 8, generatedUtc = 1_767_225_600_500)))
        assertEquals(7, progress.highWater("pc-fixture"))
        assertTrue(progress.apply(snapshot().copy(snapshotSeq = 8, generatedUtc = 1_767_225_602_000)))
        assertEquals(8, progress.highWater("pc-fixture"))
        assertFalse(progress.apply(snapshot()))
        assertEquals("pc-fixture", progress.applied()!!.stamp.nodeId)
    }

    @Test
    fun `invalid v2 fields are rejected before persistent apply`() {
        val storage = MemoryStorage()
        val progress = SyncProgressStore(storage, key)
        val invalid = listOf(
            snapshot().copy(v = 1),
            snapshot().copy(node = null),
            snapshot().copy(snapshotSeq = 0),
            snapshot().copy(generatedUtc = 0),
            snapshot().copy(node = "../escape"),
        )
        for (candidate in invalid) {
            assertThrows(CoreException::class.java) { progress.apply(candidate) }
        }
        assertNull(storage.bytes)
        assertNull(progress.applied())
    }

    private fun snapshot(): MobileSnapshot {
        val info = Fixtures.manifest()["snapshot"]!!.jsonObject
        val blob = Fixtures.shared(info["file"]!!.jsonPrimitive.content).readBytes()
        return MobileCrypto.decodeSnapshot(blob, key)
    }

    private fun firmKey(): SyncKey = SyncKey.fromBase64Url(
        Fixtures.manifest()["firm_key"]!!.jsonObject["base64url"]!!.jsonPrimitive.content,
    )

    private class MemoryStorage : BlobStorage {
        var bytes: ByteArray? = null
        var failNextWrite = false
        override fun read(): ByteArray? = bytes?.copyOf()
        override fun write(blob: ByteArray) {
            if (failNextWrite) {
                failNextWrite = false
                throw IOException("simulated apply failure")
            }
            bytes = blob.copyOf()
        }
    }
}
