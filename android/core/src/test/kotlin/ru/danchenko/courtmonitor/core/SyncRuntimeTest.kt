package ru.danchenko.courtmonitor.core

import java.security.MessageDigest
import java.time.Instant
import java.util.ArrayDeque
import java.util.Base64
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class SyncRuntimeTest {
    private val firmKey = SyncKey.fromBase64Url(KEY_URL)
    private val pairingCipher = TestCipher(SyncKey(ByteArray(32) { 42 }))

    @Test
    fun `relay runtime applies persists restores and sends one frozen packet`() {
        val store = activatedStore(MemoryStorage())
        val state = store.load()!!
        val outboxStorage = MemoryStorage()
        val progressStorage = MemoryStorage()
        val pendingStorage = MemoryStorage()
        val outbox = RelayOutbox(outboxStorage, state.nodeId)
        val progress = SyncProgressStore(progressStorage, firmKey)
        val pending = PendingOverlayStore(pendingStorage, state.nodeId, firmKey)
        outbox.enqueueEdit("cases", "case-runtime", buildJsonObject { put("status", "new") }, key = firmKey)
        val packet = outbox.packet()!!
        val transport = FakeTransport().also {
            it.reply(200, snapshotResponse(snapshotBlob()))
            it.reply(200, """{"accepted":[{"entry_id":"${packet.entry.eid}","seq":1}],"next_cursor":1}""")
        }
        val runtime = runtime(store, state, outbox, progress, pending, transport)

        assertNull(runtime.current())
        // Обновление license/role не меняет pairing и не инвалидирует runtime.
        store.saveAccess(access(), NOW, expectedPairing = state)
        val result = runtime.relay()

        assertTrue(result.applied)
        assertTrue(result.sent)
        assertEquals(7, result.current!!.stamp.sequence)
        assertEquals("pc-fixture", result.current!!.stamp.nodeId)
        assertEquals(snapshot().cases.size, result.current!!.snapshot.cases.size)
        assertEquals(0, outbox.count())
        assertEquals(1, pending.count())
        assertEquals(2, transport.calls.size)
        assertEquals("GET", transport.calls[0].method)
        assertEquals("POST", transport.calls[1].method)
        assertEquals(packet.id, transport.calls[1].idempotencyKey)

        val restoredOutbox = RelayOutbox(outboxStorage, state.nodeId)
        val restoredProgress = SyncProgressStore(progressStorage, firmKey)
        val restoredPending = PendingOverlayStore(pendingStorage, state.nodeId, firmKey)
        val restored = runtime(store, state, restoredOutbox, restoredProgress, restoredPending, transport).current()

        assertEquals(result.current!!.stamp, restored!!.stamp)
        assertEquals(result.current!!.snapshot.cases, restored.snapshot.cases)
        assertEquals(0, restoredOutbox.count())
        assertEquals(packet.entry.eid, restoredPending.edits().single().eid)
        assertEquals(7, restoredProgress.highWater("pc-fixture"))
        assertEquals(2, transport.calls.size)
    }

    @Test
    fun `failed ack retains frozen packet for restored runtime retry`() {
        val store = activatedStore(MemoryStorage())
        val state = store.load()!!
        val outboxStorage = MemoryStorage()
        val progressStorage = MemoryStorage()
        val pendingStorage = MemoryStorage()
        val outbox = RelayOutbox(outboxStorage, state.nodeId)
        val progress = SyncProgressStore(progressStorage, firmKey)
        val pending = PendingOverlayStore(pendingStorage, state.nodeId, firmKey)
        outbox.enqueueEdit("cases", "case-retry", buildJsonObject { put("status", "new") }, key = firmKey)
        val packet = outbox.packet()!!
        val blob = snapshotBlob()
        val transport = FakeTransport().also {
            it.reply(200, snapshotResponse(blob))
            it.reply(503, """{"error":"temporary"}""")
        }

        assertThrows(ChannelException::class.java) {
            runtime(store, state, outbox, progress, pending, transport).relay()
        }
        assertEquals(packet, outbox.activePacket())
        assertEquals(7, progress.applied()!!.stamp.sequence)

        transport.reply(200, snapshotResponse(blob))
        transport.reply(200, """{"accepted":[{"entry_id":"${packet.entry.eid}","seq":1}],"next_cursor":1}""")
        val restoredOutbox = RelayOutbox(outboxStorage, state.nodeId)
        val restoredProgress = SyncProgressStore(progressStorage, firmKey)
        val restoredPending = PendingOverlayStore(pendingStorage, state.nodeId, firmKey)
        val result = runtime(store, state, restoredOutbox, restoredProgress, restoredPending, transport).relay()

        assertFalse(result.applied)
        assertTrue(result.sent)
        assertEquals(0, restoredOutbox.count())
        assertEquals(4, transport.calls.size)
        assertEquals(packet.id, transport.calls[1].idempotencyKey)
        assertEquals(packet.id, transport.calls[3].idempotencyKey)
    }

    @Test
    fun `reset and re-pairing invalidate old runtime before network and preserve packet`() {
        val store = activatedStore(MemoryStorage())
        val state = store.load()!!
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        val progress = SyncProgressStore(MemoryStorage(), firmKey)
        val pending = PendingOverlayStore(MemoryStorage(), state.nodeId, firmKey)
        outbox.enqueueEdit("cases", "case-stale", buildJsonObject { put("status", "new") }, key = firmKey)
        val packet = outbox.packet()!!
        val transport = FakeTransport()
        val stale = runtime(store, state, outbox, progress, pending, transport)

        store.reset()
        val repaired = store.saveActivatedPairing(PairInfo.parse(RELAY_PAIR), null, access(), NOW)
        assertNotEquals(state.nodeId, repaired.nodeId)

        val view = assertThrows(ChannelException::class.java) { stale.current() }
        val sync = assertThrows(ChannelException::class.java) { stale.relay() }

        assertEquals(ChannelErrorKind.UNAUTHORIZED, view.kind)
        assertEquals(ChannelErrorKind.UNAUTHORIZED, sync.kind)
        assertTrue(transport.calls.isEmpty())
        assertEquals(packet, outbox.activePacket())
        assertEquals(1, outbox.count())
        assertEquals(0, pending.count())
        assertNull(progress.applied())
    }

    @Test
    fun `missing channel unpaired state and mismatched node fail closed`() {
        val store = activatedStore(MemoryStorage())
        val state = store.load()!!
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        val progress = SyncProgressStore(MemoryStorage(), firmKey)
        val pending = PendingOverlayStore(MemoryStorage(), state.nodeId, firmKey)
        val runtime = SyncRuntime.create(
            store, state, outbox, progress, pending, clock = { NOW },
        )

        val relay = assertThrows(ChannelException::class.java) { runtime.relay() }
        val wifi = assertThrows(ChannelException::class.java) { runtime.wifi() }
        assertEquals(ChannelErrorKind.UNAUTHORIZED, relay.kind)
        assertEquals(ChannelErrorKind.UNAUTHORIZED, wifi.kind)
        assertNull(progress.applied())

        val mismatched = RelayOutbox(MemoryStorage(), "android-other1")
        val nodeError = assertThrows(ChannelException::class.java) {
            SyncRuntime.create(store, state, mismatched, progress, pending, clock = { NOW })
        }
        assertEquals(ChannelErrorKind.UNAUTHORIZED, nodeError.kind)

        val unpaired = state.reset()
        val unpairedOutbox = RelayOutbox(MemoryStorage(), unpaired.nodeId)
        val unpairedPending = PendingOverlayStore(MemoryStorage(), unpaired.nodeId, firmKey)
        val pairingError = assertThrows(ChannelException::class.java) {
            SyncRuntime.create(
                store, unpaired, unpairedOutbox, progress, unpairedPending, clock = { NOW },
            )
        }
        assertEquals(ChannelErrorKind.UNAUTHORIZED, pairingError.kind)
    }

    private fun runtime(
        store: EncryptedPairingStore,
        state: PairingState,
        outbox: RelayOutbox,
        progress: SyncProgressStore,
        pending: PendingOverlayStore,
        transport: FakeTransport,
    ): SyncRuntime = SyncRuntime.create(
        store = store,
        expected = state,
        outbox = outbox,
        progress = progress,
        pending = pending,
        relayClient = RelayClient(state, transport),
        clock = { NOW },
    )

    private fun activatedStore(storage: MemoryStorage): EncryptedPairingStore {
        val identity = PairingState(INSTALL_ID, "android-test01")
        val plaintext = MobileJson.encodeToString(PairingStateData.serializer(), identity.data()).toByteArray()
        storage.write(pairingCipher.seal(plaintext))
        return EncryptedPairingStore(storage, pairingCipher).also {
            it.saveActivatedPairing(PairInfo.parse(RELAY_PAIR), null, access(), NOW)
        }
    }

    private fun access(): VerifiedAccess = SignedDocuments.verifyAccess(
        Fixtures.signed("license_active.json").readText(),
        Fixtures.signed("role.json").readText(),
        INSTALL_ID,
        NOW,
    )

    private fun snapshot(): MobileSnapshot = MobileCrypto.decodeSnapshot(snapshotBlob(), firmKey)

    private fun snapshotBlob(): ByteArray {
        val name = Fixtures.manifest()["snapshot"]!!.jsonObject["file"]!!.jsonPrimitive.content
        return Fixtures.shared(name).readBytes()
    }

    private fun snapshotResponse(blob: ByteArray): String = buildJsonObject {
        putJsonArray("items") {
            addJsonObject {
                put("node_id", "pc-fixture")
                put("server_seq", 7)
                put("blob_b64", Base64.getEncoder().encodeToString(blob))
                put("sha256", sha256(blob))
            }
        }
    }.toString()

    private fun sha256(blob: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(blob).joinToString("") { "%02x".format(it.toInt() and 0xff) }

    private class TestCipher(private val key: SyncKey) : PairingCipher {
        override fun seal(plaintext: ByteArray): ByteArray = key.seal(plaintext)
        override fun open(blob: ByteArray): ByteArray = key.open(blob)
    }

    private class MemoryStorage : PairingBlobStorage {
        private var bytes: ByteArray? = null
        override fun read(): ByteArray? = bytes?.copyOf()
        override fun write(blob: ByteArray) { bytes = blob.copyOf() }
    }

    private class FakeTransport : HttpTransport {
        data class Call(val method: String, val idempotencyKey: String?)
        val calls = mutableListOf<Call>()
        private val responses = ArrayDeque<HttpResponse>()

        fun reply(status: Int, body: String) {
            responses += HttpResponse(status, emptyMap(), body.toByteArray())
        }

        override fun execute(request: HttpRequest, maxResponseBytes: Int): HttpResponse {
            calls += Call(request.method, request.headers["Idempotency-Key"])
            return responses.removeFirst()
        }
    }

    companion object {
        private const val INSTALL_ID = "00000000-0000-4000-8000-000000000001"
        private const val KEY_URL = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        private const val RELAY_PAIR = "courtmon://pair?v=2&k=$KEY_URL" +
            "&r=https%3A%2F%2Frelay.example&a=activation-secret-never-log"
        private val NOW: Instant = Instant.parse("2026-12-23T12:00:00Z")
    }
}
