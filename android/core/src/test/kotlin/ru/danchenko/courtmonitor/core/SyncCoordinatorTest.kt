package ru.danchenko.courtmonitor.core

import java.io.ByteArrayOutputStream
import java.security.MessageDigest
import java.util.ArrayDeque
import java.util.Base64
import java.util.zip.Deflater
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class SyncCoordinatorTest {
    private val key = firmKey()

    @Test
    fun `relay reads applies and sends exactly one frozen journal packet`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        val progress = SyncProgressStore(MemoryStorage(), key)
        outbox.enqueueEdit("cases", "case-1", buildJsonObject { put("status", "new") }, key = key)
        val packet = outbox.packet()!!
        val transport = FakeTransport().also {
            it.reply(200, snapshotResponse(Envelope("pc-fixture", 7, snapshotBlob())))
            it.reply(200, """{"accepted":[{"entry_id":"${packet.entry.eid}","seq":1}],"next_cursor":1}""")
        }

        val result = SyncCoordinator(outbox, progress, AccessGate { }, pending(state)).relay(RelayClient(state, transport))

        assertTrue(result.applied)
        assertTrue(result.sent)
        assertEquals(7, result.current!!.stamp.sequence)
        assertEquals("pc-fixture", result.current!!.stamp.nodeId)
        assertEquals(7, progress.highWater("pc-fixture"))
        assertEquals(0, progress.wifiAfter("pc-fixture"))
        assertEquals(0, outbox.count())
        assertEquals(1, outbox.baseSeq())
        assertNull(outbox.activePacket())
        assertEquals(2, transport.calls.size)
        assertEquals("GET", transport.calls[0].request.method)
        assertEquals("https://relay.example/api/sync/snapshot", transport.calls[0].request.url.toString())
        assertEquals("POST", transport.calls[1].request.method)
        assertEquals(packet.id, transport.calls[1].request.headers["Idempotency-Key"])
    }

    @Test
    fun `equal relay snapshot is not reapplied and empty outbox is not sent`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        val progress = SyncProgressStore(MemoryStorage(), key)
        val transport = FakeTransport().also {
            it.reply(200, snapshotResponse(Envelope("pc-fixture", 7, snapshotBlob())))
            it.reply(200, snapshotResponse(Envelope("pc-fixture", 7, snapshotBlob())))
        }
        val coordinator = SyncCoordinator(outbox, progress, AccessGate { }, pending(state))
        val client = RelayClient(state, transport)

        assertTrue(coordinator.relay(client).applied)
        val restored = SyncCoordinator(outbox, progress, AccessGate { }, pending(state)).current()
        val second = coordinator.relay(client)

        assertFalse(second.applied)
        assertFalse(second.sent)
        assertEquals(restored!!.stamp, second.current!!.stamp)
        assertEquals(7, progress.highWater("pc-fixture"))
        assertEquals(2, transport.calls.size)
        assertTrue(transport.calls.all { it.request.method == "GET" })
    }

    @Test
    fun `wifi applies advances internal after and acknowledges without relay base`() {
        val state = wifiState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        val progress = SyncProgressStore(MemoryStorage(), key)
        outbox.enqueueEdit("cases", "case-wifi", buildJsonObject { put("status", "new") }, key = key)
        val packet = outbox.packet()!!
        val blob = snapshotBlob()
        val transport = FakeTransport().also {
            it.reply(200, blob, snapshotHeaders(blob, "pc-fixture", 7))
            it.reply(200, """{"accepted":["${packet.entry.eid}"],"duplicates":[]}""")
            it.reply(204, ByteArray(0))
        }
        val coordinator = SyncCoordinator(outbox, progress, AccessGate { }, pending(state))
        val channel = WifiChannel(state, transport)

        val first = coordinator.wifi(channel)
        val second = coordinator.wifi(channel)

        assertTrue(first.applied)
        assertTrue(first.sent)
        assertFalse(second.applied)
        assertFalse(second.sent)
        assertEquals(7, progress.highWater("pc-fixture"))
        assertEquals(7, progress.wifiAfter("pc-fixture"))
        assertEquals(0, outbox.baseSeq())
        assertEquals(0, outbox.count())
        assertEquals(3, transport.calls.size)
        assertEquals("https://local.test:9443/snapshot?after=0", transport.calls[0].request.url.toString())
        assertEquals("https://local.test:9443/snapshot?after=7", transport.calls[2].request.url.toString())
    }

    @Test
    fun `relay chooses freshest author before applying current snapshot`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        val progress = SyncProgressStore(MemoryStorage(), key)
        val other = snapshot().copy(
            node = "pc-other", nodeName = "Other PC", snapshotSeq = 2, generatedUtc = 1_767_225_601_000,
        )
        val transport = FakeTransport().also {
            it.reply(200, snapshotResponse(
                Envelope("pc-fixture", 7, snapshotBlob()),
                Envelope("pc-other", 8, encodeSnapshot(other)),
            ))
        }

        val result = SyncCoordinator(outbox, progress, AccessGate { }, pending(state)).relay(RelayClient(state, transport))

        assertTrue(result.applied)
        assertFalse(result.sent)
        assertEquals("pc-other", result.current!!.stamp.nodeId)
        assertEquals(2, result.current!!.stamp.sequence)
        assertEquals(2, progress.highWater("pc-other"))
    }

    @Test
    fun `invalid snapshot stops pass before send and preserves retry state`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        val progress = SyncProgressStore(MemoryStorage(), key)
        outbox.enqueueEdit("cases", "case-retry", buildJsonObject { put("status", "new") }, key = key)
        val packet = outbox.packet()!!
        val invalid = encodeSnapshot(snapshot().copy(v = 1))
        val transport = FakeTransport().also {
            it.reply(200, snapshotResponse(Envelope("pc-fixture", 7, invalid)))
        }

        val error = assertThrows(ChannelException::class.java) {
            SyncCoordinator(outbox, progress, AccessGate { }, pending(state)).relay(RelayClient(state, transport))
        }

        assertEquals(ChannelErrorKind.INVALID_SNAPSHOT, error.kind)
        assertEquals(packet, outbox.activePacket())
        assertEquals(1, outbox.count())
        assertEquals(0, outbox.baseSeq())
        assertEquals(0, progress.highWater("pc-fixture"))
        assertNull(progress.applied())
        assertEquals(1, transport.calls.size)
        assertEquals("GET", transport.calls.single().request.method)
    }

    @Test
    fun `license gate stops view and both channels before storage network or send`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueEdit("cases", "case-locked", buildJsonObject { put("status", "new") }, key = key)
        val packet = outbox.packet()!!
        val progress = SyncProgressStore(MemoryStorage(), key)
        val operations = mutableListOf<AccessOperation>()
        val gate = AccessGate { operation ->
            operations += operation
            throw ChannelException(ChannelErrorKind.LICENSE_LOCKED)
        }
        val coordinator = SyncCoordinator(outbox, progress, gate, pending(state))
        val transport = FakeTransport()

        val view = assertThrows(ChannelException::class.java) { coordinator.current() }
        val relay = assertThrows(ChannelException::class.java) {
            coordinator.relay(RelayClient(state, transport))
        }
        val wifi = assertThrows(ChannelException::class.java) {
            coordinator.wifi(WifiChannel(wifiState(), transport))
        }

        assertEquals(ChannelErrorKind.LICENSE_LOCKED, view.kind)
        assertEquals(ChannelErrorKind.LICENSE_LOCKED, relay.kind)
        assertEquals(ChannelErrorKind.LICENSE_LOCKED, wifi.kind)
        assertEquals(listOf(AccessOperation.VIEW, AccessOperation.SYNC, AccessOperation.SYNC), operations)
        assertTrue(transport.calls.isEmpty())
        assertEquals(packet, outbox.activePacket())
        assertEquals(1, outbox.count())
        assertNull(progress.applied())
    }

    @Test
    fun `license is reevaluated immediately before apply and before send`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueEdit("cases", "case-before-apply", buildJsonObject { put("status", "new") }, key = key)
        val packet = outbox.packet()!!
        val progress = SyncProgressStore(MemoryStorage(), key)
        val transport = FakeTransport().also {
            it.reply(200, snapshotResponse(Envelope("pc-fixture", 7, snapshotBlob())))
        }
        var calls = 0
        val denyBeforeApply = AccessGate {
            calls += 1
            if (calls == 2) throw ChannelException(ChannelErrorKind.LICENSE_LOCKED)
        }
        assertThrows(ChannelException::class.java) {
            SyncCoordinator(outbox, progress, denyBeforeApply, pending(state)).relay(RelayClient(state, transport))
        }
        assertEquals(2, calls)
        assertNull(progress.applied())
        assertEquals(packet, outbox.activePacket())
        assertEquals(1, transport.calls.size)

        val secondOutbox = RelayOutbox(MemoryStorage(), state.nodeId)
        secondOutbox.enqueueEdit("cases", "case-before-send", buildJsonObject { put("status", "new") }, key = key)
        val secondPacket = secondOutbox.packet()!!
        val secondProgress = SyncProgressStore(MemoryStorage(), key)
        val secondTransport = FakeTransport().also {
            it.reply(200, snapshotResponse(Envelope("pc-fixture", 7, snapshotBlob())))
        }
        calls = 0
        val denyBeforeSend = AccessGate {
            calls += 1
            if (calls == 3) throw ChannelException(ChannelErrorKind.LICENSE_LOCKED)
        }
        assertThrows(ChannelException::class.java) {
            SyncCoordinator(secondOutbox, secondProgress, denyBeforeSend, pending(state)).relay(RelayClient(state, secondTransport))
        }
        assertEquals(3, calls)
        assertEquals(7, secondProgress.applied()!!.stamp.sequence)
        assertEquals(secondPacket, secondOutbox.activePacket())
        assertEquals(1, secondTransport.calls.size)
        assertEquals("GET", secondTransport.calls.single().request.method)
    }

    @Test
    fun `network ack retains overlay until a newer applied snapshot confirms q`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        val progress = SyncProgressStore(MemoryStorage(), key)
        val pending = pending(state)
        val base = snapshot().copy(cases = listOf(
            MobileSnapshot.CaseRecord(g = "case-overlay", notes = "исходная заметка"),
        ))
        val gid = requireNotNull(base.cases.first().g)
        val originalNotes = base.cases.first().notes
        val queued = pending.enqueueEdit(
            outbox, "cases", gid, buildJsonObject { put("notes", "локальная правка") },
        )
        val packet = outbox.packet()!!
        val confirmed = base.copy(
            relayPeers = mapOf(state.nodeId to queued.q),
            snapshotSeq = base.snapshotSeq!! + 1,
            generatedUtc = base.generatedUtc!! + 1_000,
        )
        val transport = FakeTransport().also {
            it.reply(200, snapshotResponse(Envelope("pc-fixture", 7, encodeSnapshot(base))))
            it.reply(200, """{"accepted":[{"entry_id":"${queued.eid}","seq":1}],"next_cursor":1}""")
            it.reply(200, snapshotResponse(Envelope("pc-fixture", 8, encodeSnapshot(confirmed))))
        }
        val coordinator = SyncCoordinator(outbox, progress, AccessGate { }, pending)
        val client = RelayClient(state, transport)

        val first = coordinator.relay(client)
        assertTrue(first.sent)
        assertEquals(0, outbox.count())
        assertEquals(1, pending.count())
        assertEquals("локальная правка", first.current!!.snapshot.cases.first { it.g == gid }.notes)

        val second = coordinator.relay(client)
        assertTrue(second.applied)
        assertFalse(second.sent)
        assertEquals(0, pending.count())
        assertEquals(originalNotes, second.current!!.snapshot.cases.first { it.g == gid }.notes)
        assertEquals(3, transport.calls.size)
    }

    private fun pending(state: PairingState): PendingOverlayStore =
        PendingOverlayStore(MemoryStorage(), state.nodeId, key)

    private fun relayState(): PairingState {
        val pair = PairInfo.parse(
            "courtmon://pair?k=$KEY_URL&v=2&r=https%3A%2F%2Frelay.example&a=$ACTIVATION",
        )
        return PairingState.fresh().withPairing(pair, null)
    }

    private fun wifiState(): PairingState {
        val pair = PairInfo.parse(
            "courtmon://pair?k=$KEY_URL&v=2&h=https%3A%2F%2Flocal.test%3A9443" +
                "&o=${"ab".repeat(16)}&fp=${"11".repeat(32)}&n=pc-fixture",
        )
        return PairingState.fresh().withPairing(pair, WIFI_TOKEN)
    }

    private fun firmKey(): SyncKey = SyncKey.fromBase64Url(KEY_URL)

    private fun snapshot(): MobileSnapshot = MobileCrypto.decodeSnapshot(snapshotBlob(), key)

    private fun snapshotBlob(): ByteArray {
        val name = Fixtures.manifest()["snapshot"]!!.jsonObject["file"]!!.jsonPrimitive.content
        return Fixtures.shared(name).readBytes()
    }

    private fun encodeSnapshot(snapshot: MobileSnapshot): ByteArray {
        val plaintext = MobileJson.encodeToString(MobileSnapshot.serializer(), snapshot).toByteArray()
        return key.seal(deflate(plaintext))
    }

    private fun deflate(data: ByteArray): ByteArray {
        val deflater = Deflater(9, true)
        return try {
            deflater.setInput(data)
            deflater.finish()
            val output = ByteArrayOutputStream()
            val buffer = ByteArray(4096)
            while (!deflater.finished()) {
                val count = deflater.deflate(buffer)
                if (count > 0) output.write(buffer, 0, count)
            }
            output.toByteArray()
        } finally {
            deflater.end()
        }
    }

    private data class Envelope(val node: String, val serverSequence: Long, val blob: ByteArray)

    private fun snapshotResponse(vararg items: Envelope): String = buildJsonObject {
        putJsonArray("items") {
            for (item in items) {
                addJsonObject {
                    put("node_id", item.node)
                    put("server_seq", item.serverSequence)
                    put("blob_b64", Base64.getEncoder().encodeToString(item.blob))
                    put("sha256", sha256(item.blob))
                }
            }
        }
    }.toString()

    private fun snapshotHeaders(blob: ByteArray, node: String, sequence: Long): Map<String, List<String>> = mapOf(
        "Content-Type" to listOf("application/octet-stream"),
        "X-CourtMon-Node" to listOf(node),
        "X-CourtMon-Snapshot-Seq" to listOf(sequence.toString()),
        "X-CourtMon-SHA256" to listOf(sha256(blob)),
    )

    private fun sha256(blob: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(blob).joinToString("") { "%02x".format(it.toInt() and 0xff) }

    private class MemoryStorage : BlobStorage {
        private var bytes: ByteArray? = null
        override fun read(): ByteArray? = bytes?.copyOf()
        override fun write(blob: ByteArray) { bytes = blob.copyOf() }
    }

    private class FakeTransport : HttpTransport {
        data class Call(val request: HttpRequest, val limit: Int)
        val calls = mutableListOf<Call>()
        private val responses = ArrayDeque<HttpResponse>()

        fun reply(status: Int, body: String, headers: Map<String, List<String>> = emptyMap()) {
            reply(status, body.toByteArray(), headers)
        }

        fun reply(status: Int, body: ByteArray = ByteArray(0), headers: Map<String, List<String>> = emptyMap()) {
            responses += HttpResponse(status, headers, body)
        }

        override fun execute(request: HttpRequest, maxResponseBytes: Int): HttpResponse {
            calls += Call(request, maxResponseBytes)
            return responses.removeFirst()
        }
    }

    companion object {
        private const val KEY_URL = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        private const val ACTIVATION = "activation-secret-never-log"
        private const val WIFI_TOKEN = "wifi-pair-token-secret-never-log-32"
    }
}
