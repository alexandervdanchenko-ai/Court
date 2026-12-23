package ru.danchenko.courtmonitor.core

import java.io.IOException
import java.time.Instant
import java.util.ArrayDeque
import java.util.Base64
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class RelayActivationFlowTest {
    @Test
    fun `activation commits pairing license and role in one encrypted write and restores access gate`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 20 }))
        seedIdentity(storage, cipher)
        storage.writes = 0
        val store = EncryptedPairingStore(storage, cipher)
        val transport = FakeTransport().also { it.reply(200, licenseResponse(license(), role())) }
        var clockCalls = 0
        val flow = RelayActivationFlow(
            store,
            clock = { clockCalls += 1; NOW },
            clientFactory = { RelayClient(it, transport) },
        )

        val saved = flow.activate(PairInfo.parse(PAIR), WIFI_TOKEN)

        assertTrue(saved.isPaired)
        assertEquals(fixtureInstallId, saved.access(NOW).license.installId)
        assertEquals(fixtureInstallId, saved.access(NOW).role!!.primary)
        assertEquals(WIFI_TOKEN, saved.wifiPairToken)
        assertEquals(1, storage.writes)
        assertEquals(1, clockCalls)
        assertEquals(listOf("/root/api/activate"), transport.calls)

        val restoredStore = EncryptedPairingStore(storage, cipher)
        val restored = restoredStore.load()!!
        assertEquals(saved.toString(), restored.toString())
        assertEquals(fixtureInstallId, restored.access(NOW).role!!.primary)
        val restoredFlow = RelayActivationFlow(restoredStore, clock = { NOW })
        restoredFlow.accessGate().require(AccessOperation.VIEW)
        restoredFlow.accessGate().require(AccessOperation.SYNC)
        val disk = String(storage.blob!!, Charsets.ISO_8859_1)
        for (secret in listOf("activation-secret", WIFI_TOKEN, "courtmon-license/1", "courtmon-role/1")) {
            assertFalse(disk.contains(secret))
        }
    }

    @Test
    fun `refresh preserves pairing clears removed role and samples clock once`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 21 }))
        val store = seedActivated(storage, cipher)
        storage.writes = 0
        val transport = FakeTransport().also { it.reply(200, licenseResponse(license(), null)) }
        var clockCalls = 0
        val flow = RelayActivationFlow(
            store,
            clock = { clockCalls += 1; NOW },
            clientFactory = { RelayClient(it, transport) },
        )

        val refreshed = flow.refresh()

        assertNull(refreshed.access(NOW).role)
        assertEquals(fixtureInstallId, refreshed.access(NOW).license.installId)
        assertEquals(WIFI_TOKEN, refreshed.wifiPairToken)
        assertEquals(1, storage.writes)
        assertEquals(1, clockCalls)
        assertEquals(listOf("/root/api/license"), transport.calls)
        assertNull(EncryptedPairingStore(storage, cipher).load()!!.access(NOW).role)
    }

    @Test
    fun `invalid activation signature network error and failed write retain unpaired identity`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 22 }))
        seedIdentity(storage, cipher)
        val store = EncryptedPairingStore(storage, cipher)
        val before = storage.blob!!.copyOf()
        var clockCalls = 0
        val clock: () -> Instant = { clockCalls += 1; NOW }

        val invalidTransport = FakeTransport().also {
            it.reply(200, licenseResponse(license().replace("2027-01-22", "2037-01-22"), role()))
        }
        val invalid = RelayActivationFlow(store, clock) { RelayClient(it, invalidTransport) }
        val invalidError = assertThrows(ChannelException::class.java) {
            invalid.activate(PairInfo.parse(PAIR), WIFI_TOKEN)
        }
        assertEquals(ChannelErrorKind.INVALID_LICENSE, invalidError.kind)
        assertArrayEquals(before, storage.blob)
        assertFalse(store.load()!!.isPaired)

        val networkTransport = FakeTransport().also { it.error = ChannelException(ChannelErrorKind.NETWORK) }
        val network = RelayActivationFlow(store, clock) { RelayClient(it, networkTransport) }
        val networkError = assertThrows(ChannelException::class.java) {
            network.activate(PairInfo.parse(PAIR), WIFI_TOKEN)
        }
        assertEquals(ChannelErrorKind.NETWORK, networkError.kind)
        assertArrayEquals(before, storage.blob)
        assertFalse(store.load()!!.isPaired)

        val writeTransport = FakeTransport().also { it.reply(200, licenseResponse(license(), role())) }
        val write = RelayActivationFlow(store, clock) { RelayClient(it, writeTransport) }
        storage.failNextWrite = true
        assertThrows(CoreException::class.java) { write.activate(PairInfo.parse(PAIR), WIFI_TOKEN) }
        assertArrayEquals(before, storage.blob)
        assertFalse(store.load()!!.isPaired)
        assertEquals(3, clockCalls)
    }

    @Test
    fun `invalid refresh network error and failed write retain prior signed role`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 23 }))
        val store = seedActivated(storage, cipher)
        storage.writes = 0
        val before = storage.blob!!.copyOf()
        var clockCalls = 0
        val clock: () -> Instant = { clockCalls += 1; NOW }

        val invalidTransport = FakeTransport().also {
            it.reply(200, licenseResponse(license(), Fixtures.signed("role_other_firm.json").readText()))
        }
        val invalid = RelayActivationFlow(store, clock) { RelayClient(it, invalidTransport) }
        val invalidError = assertThrows(ChannelException::class.java) { invalid.refresh() }
        assertEquals(ChannelErrorKind.INVALID_LICENSE, invalidError.kind)
        assertArrayEquals(before, storage.blob)

        val networkTransport = FakeTransport().also { it.error = ChannelException(ChannelErrorKind.NETWORK) }
        val network = RelayActivationFlow(store, clock) { RelayClient(it, networkTransport) }
        val networkError = assertThrows(ChannelException::class.java) { network.refresh() }
        assertEquals(ChannelErrorKind.NETWORK, networkError.kind)
        assertArrayEquals(before, storage.blob)

        val writeTransport = FakeTransport().also { it.reply(200, licenseResponse(license(), null)) }
        val write = RelayActivationFlow(store, clock) { RelayClient(it, writeTransport) }
        storage.failNextWrite = true
        assertThrows(CoreException::class.java) { write.refresh() }
        assertArrayEquals(before, storage.blob)
        assertEquals(fixtureInstallId, store.load()!!.access(NOW).role!!.primary)
        assertEquals(0, storage.writes)
        assertEquals(3, clockCalls)
    }

    @Test
    fun `reset rotates node and subsequent activation keeps fresh channel identity`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 26 }))
        val store = seedActivated(storage, cipher)
        val oldNode = store.load()!!.nodeId

        val reset = store.reset()

        assertEquals(fixtureInstallId, reset.installId)
        assertNotEquals(oldNode, reset.nodeId)
        assertFalse(reset.isPaired)
        assertEquals(reset.nodeId, store.load()!!.nodeId)
        val transport = FakeTransport().also { it.reply(200, licenseResponse(license(), role())) }
        val flow = RelayActivationFlow(store, clock = { NOW }) { RelayClient(it, transport) }

        val activated = flow.activate(PairInfo.parse(PAIR), WIFI_TOKEN)

        assertEquals(reset.nodeId, activated.nodeId)
        assertNotEquals(oldNode, activated.nodeId)
        assertEquals(fixtureInstallId, activated.access(NOW).role!!.primary)
        assertEquals(listOf("/root/api/activate"), transport.calls)
    }

    @Test
    fun `refresh cannot transfer signed access to pairing replaced during network call`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 25 }))
        val store = seedActivated(storage, cipher)
        val otherKey = Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32) { 9 })
        val otherPair = PairInfo.parse(
            "courtmon://pair?k=$otherKey&v=2&r=https%3A%2F%2Fother.example&a=other-secret",
        )
        val transport = FakeTransport().also {
            it.beforeExecute = {
                store.reset()
                store.savePairing(otherPair)
            }
            it.reply(200, licenseResponse(license(), role()))
        }
        val flow = RelayActivationFlow(store, clock = { NOW }) { RelayClient(it, transport) }

        assertThrows(CoreException::class.java) { flow.refresh() }

        val replaced = store.load()!!
        assertEquals("other-secret", replaced.activationKey)
        assertArrayEquals(ByteArray(32) { 9 }, replaced.firmKey()!!.raw)
        val cleared = assertThrows(ChannelException::class.java) { replaced.access(NOW) }
        assertEquals(ChannelErrorKind.UNAUTHORIZED, cleared.kind)
        assertEquals(listOf("/root/api/license"), transport.calls)
    }

    @Test
    fun `primary flow rejects reactivation and refresh before relay pairing without network`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 24 }))
        val store = seedActivated(storage, cipher)
        val before = storage.blob!!.copyOf()
        val transport = FakeTransport()
        val flow = RelayActivationFlow(store, clock = { NOW }) { RelayClient(it, transport) }

        assertThrows(CoreException::class.java) { flow.activate(PairInfo.parse(PAIR), WIFI_TOKEN) }
        assertTrue(transport.calls.isEmpty())
        assertArrayEquals(before, storage.blob)
        assertEquals(fixtureInstallId, store.load()!!.access(NOW).role!!.primary)

        val unpairedStorage = MemoryStorage()
        seedIdentity(unpairedStorage, cipher)
        val unpairedBefore = unpairedStorage.blob!!.copyOf()
        val unpairedTransport = FakeTransport()
        val unpaired = RelayActivationFlow(
            EncryptedPairingStore(unpairedStorage, cipher),
            clock = { NOW },
        ) { RelayClient(it, unpairedTransport) }
        val error = assertThrows(ChannelException::class.java) { unpaired.refresh() }
        assertEquals(ChannelErrorKind.UNAUTHORIZED, error.kind)
        assertTrue(unpairedTransport.calls.isEmpty())
        assertArrayEquals(unpairedBefore, unpairedStorage.blob)
    }

    private fun seedActivated(storage: MemoryStorage, cipher: TestCipher): EncryptedPairingStore {
        seedIdentity(storage, cipher)
        val store = EncryptedPairingStore(storage, cipher)
        val access = SignedDocuments.verifyAccess(license(), role(), fixtureInstallId, NOW)
        store.saveActivatedPairing(PairInfo.parse(PAIR), WIFI_TOKEN, access, NOW)
        return store
    }

    private fun seedIdentity(storage: MemoryStorage, cipher: TestCipher) {
        val state = PairingState(fixtureInstallId, "android-test01")
        val plaintext = MobileJson.encodeToString(PairingStateData.serializer(), state.data()).toByteArray()
        storage.write(cipher.seal(plaintext))
    }

    private fun license(): String = Fixtures.signed("license_active.json").readText()

    private fun role(): String = Fixtures.signed("role.json").readText()

    private fun licenseResponse(license: String, role: String?): String = buildJsonObject {
        put("license", license)
        role?.let { put("role", it) }
    }.toString()

    private class TestCipher(private val key: SyncKey) : PairingCipher {
        override fun seal(plaintext: ByteArray): ByteArray = key.seal(plaintext)
        override fun open(blob: ByteArray): ByteArray = key.open(blob)
    }

    private class MemoryStorage : PairingBlobStorage {
        var blob: ByteArray? = null
        var failNextWrite = false
        var writes = 0

        override fun read(): ByteArray? = blob?.copyOf()

        override fun write(blob: ByteArray) {
            if (failNextWrite) {
                failNextWrite = false
                throw IOException("simulated write failure")
            }
            this.blob = blob.copyOf()
            writes += 1
        }
    }

    private class FakeTransport : HttpTransport {
        val calls = mutableListOf<String>()
        val responses = ArrayDeque<HttpResponse>()
        var error: ChannelException? = null
        var beforeExecute: () -> Unit = {}

        fun reply(status: Int, body: String) {
            responses += HttpResponse(status, emptyMap(), body.toByteArray())
        }

        override fun execute(request: HttpRequest, maxResponseBytes: Int): HttpResponse {
            calls += request.url.path
            beforeExecute()
            error?.let { throw it }
            return responses.removeFirst()
        }
    }

    companion object {
        private const val fixtureInstallId = "00000000-0000-4000-8000-000000000001"
        private const val encodedKey = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        private const val WIFI_TOKEN = "wifi-pair-token-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
        private const val PAIR = "courtmon://pair?v=2&k=$encodedKey" +
            "&r=https%3A%2F%2Frelay.example%3A8443%2Froot&a=activation-secret" +
            "&h=https%3A%2F%2F192.168.1.20%3A47651&o=00112233445566778899aabbccddeeff" +
            "&fp=abababababababababababababababababababababababababababababababab&n=pc-node" +
            "&tg=123456789&g=legacy-gist&t=gist-secret"
        private val NOW: Instant = Instant.parse("2026-12-23T12:00:00Z")
    }
}
