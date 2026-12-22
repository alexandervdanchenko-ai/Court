package ru.danchenko.courtmonitor.core

import java.security.MessageDigest
import java.util.Base64
import java.util.zip.Deflater
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Test

class SyncCryptoTest {
    private fun legacyKey(): SyncKey = SyncKey.fromBase64Url(Fixtures.legacy("pair.txt").readText().trim().substringAfter("k="))

    @Test
    fun `legacy Python snapshot and journal decode with full case model`() {
        val snapshot = MobileCrypto.decodeSnapshot(Fixtures.legacy("snapshot.bin").readBytes(), legacyKey())
        assertEquals(1, snapshot.cases.size)
        val case = snapshot.cases.single()
        assertEquals("02-4855/2026", case.shortNumber)
        assertEquals(81, case.rid)
        assertEquals("Бутырский районный суд", case.court)
        assertEquals("delayed", case.writ?.state)
        assertEquals("Подготовить возражения", case.plan?.single()?.text)
        assertEquals(false, case.deadlines?.single()?.done)
        assertEquals(120L, snapshot.peers?.get("ios0001"))
        assertEquals(true, case.brief?.contains("Суть"))

        val entry = legacyKey().readJournalLine(Fixtures.legacy("journal.txt").readText())
        assertEquals("cases", entry["t"]?.jsonPrimitive?.content)
        assertEquals("Примечание", entry["v"]?.jsonObject?.get("notes")?.jsonPrimitive?.content)
    }

    @Test
    fun `shared v2 fixtures match manifest hashes authors counters and journal`() {
        val manifest = Fixtures.manifest()
        val keyInfo = manifest["firm_key"]!!.jsonObject
        val key = SyncKey.fromBase64Url(keyInfo["base64url"]!!.jsonPrimitive.content)
        val snapshotInfo = manifest["snapshot"]!!.jsonObject
        val bytes = Fixtures.shared(snapshotInfo["file"]!!.jsonPrimitive.content).readBytes()
        assertEquals(snapshotInfo["sha256"]!!.jsonPrimitive.content, sha256(bytes))
        val snapshot = MobileCrypto.decodeSnapshot(bytes, key)
        assertEquals(2, snapshot.v)
        assertEquals("pc-fixture", snapshot.node)
        assertEquals(7L, snapshot.snapshotSeq)
        assertEquals(1_767_225_600_000L, snapshot.generatedUtc)
        assertEquals(1L, snapshot.relayPeers?.get("iphone-fixture"))
        assertEquals(4096L, snapshot.peers?.get("iphone-fixture"))

        val entryInfo = manifest["journal_entry"]!!.jsonObject
        val sealed = Fixtures.shared(entryInfo["file"]!!.jsonPrimitive.content).readText().trim()
        val entry = key.readJournalLine(sealed)
        assertEquals("123e4567-e89b-42d3-a456-426614174000", entry["eid"]!!.jsonPrimitive.content)
        assertEquals(1L, entry["q"]!!.jsonPrimitive.long)
        assertEquals("iphone-fixture", entry["n"]!!.jsonPrimitive.content)
        assertEquals("settings", entry["t"]!!.jsonPrimitive.content)
        assertEquals("summary_time", entry["v"]!!.jsonObject["key"]!!.jsonPrimitive.content)
        assertEquals("09:30", entry["v"]!!.jsonObject["value"]!!.jsonPrimitive.content)
    }

    @Test
    fun `aes gcm round trip rejects tampering wrong key and short blob`() {
        val key = legacyKey()
        val plaintext = "секретные данные дела".toByteArray()
        val sealed = key.seal(plaintext)
        assertArrayEquals(plaintext, key.open(sealed))
        assertEquals(plaintext.size + 28, sealed.size)
        val changed = sealed.copyOf().also { it[it.lastIndex] = (it.last().toInt() xor 1).toByte() }
        assertThrows(CoreException::class.java) { key.open(changed) }
        assertThrows(CoreException::class.java) { SyncKey(ByteArray(32) { 31 }).open(sealed) }
        assertThrows(CoreException::class.java) { key.open(ByteArray(27)) }
    }

    @Test
    fun `raw deflate v2 round trip enforces output limit and rejects trailing data`() {
        val json = "{\"v\":2,\"generated\":\"2026-10-05 10:40\",\"generated_utc\":1791192000123,\"snapshot_seq\":7,\"node\":\"pc-a\",\"cases\":[]}"
        val compressed = deflate(json.toByteArray())
        val decoded = MobileCrypto.decodeSnapshot(legacyKey().seal(compressed), legacyKey())
        assertEquals("pc-a", decoded.node)
        assertEquals(7L, decoded.snapshotSeq)
        assertEquals(1_791_192_000_123L, decoded.generatedUtc)
        assertThrows(CoreException::class.java) { MobileCrypto.inflateRaw(compressed, 10) }
        assertThrows(CoreException::class.java) { MobileCrypto.inflateRaw(compressed + 1, 1024) }
        assertThrows(CoreException::class.java) { MobileCrypto.inflateRaw(compressed.copyOf(2), 1024) }
    }

    @Test
    fun `strict relay base64 is canonical and bounded`() {
        val bytes = byteArrayOf(0, 1, 2, -3, -2, -1)
        val encoded = Base64.getEncoder().encodeToString(bytes)
        assertArrayEquals(bytes, StrictBase64.decode(encoded, bytes.size))
        assertThrows(CoreException::class.java) { StrictBase64.decode(encoded + "\n", bytes.size) }
        assertThrows(CoreException::class.java) { StrictBase64.decode(encoded, bytes.size - 1) }
        assertThrows(CoreException::class.java) { StrictBase64.decode("AA=A", 16) }
        assertThrows(CoreException::class.java) { StrictBase64.decode("", 16) }
    }

    private fun sha256(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }

    private fun deflate(data: ByteArray): ByteArray {
        val deflater = Deflater(9, true)
        return try {
            deflater.setInput(data)
            deflater.finish()
            val output = ByteArray(data.size * 2 + 128)
            val count = deflater.deflate(output)
            output.copyOf(count)
        } finally {
            deflater.end()
        }
    }
}
