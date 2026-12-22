package ru.danchenko.courtmonitor.core

import java.io.IOException
import java.time.Instant
import java.util.Base64
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PairingStoreTest {
    private val fixtureInstallId = "00000000-0000-4000-8000-000000000001"
    private val encodedKey = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
    private val oneTimeCode = "00112233445566778899aabbccddeeff"
    private val wifiToken = "wifi-pair-token-" + "x".repeat(40)
    private val fullPairCode = "courtmon://pair?v=2&k=$encodedKey" +
        "&r=https%3A%2F%2Frelay.example%3A8443%2Froot&a=activation-secret" +
        "&h=https%3A%2F%2F192.168.1.20%3A47651&o=$oneTimeCode&fp=${"ab".repeat(32)}&n=pc-node" +
        "&tg=123456789&g=legacy-gist&t=gist-secret"

    @Test
    fun `state survives reopen with stable identity and encrypted secrets`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 7 }))
        val store = EncryptedPairingStore(storage, cipher)
        val identity = store.loadOrCreate()
        val saved = store.savePairing(PairInfo.parse(fullPairCode), wifiToken)

        val restored = EncryptedPairingStore(storage, cipher).load()!!
        assertEquals(identity.installId, restored.installId)
        assertEquals(identity.nodeId, restored.nodeId)
        assertEquals(saved.toString(), restored.toString())
        assertArrayEquals(ByteArray(32) { it.toByte() }, restored.firmKey()!!.raw)
        assertEquals("activation-secret", restored.activationKey)
        assertEquals(wifiToken, restored.wifiPairToken)
        val wifi = restored.wifi!!
        assertEquals("https://192.168.1.20:47651", wifi.url.toString())
        assertEquals("ab".repeat(32), wifi.pinnedSpki)
        assertEquals("pc-node", wifi.pcNode)
        assertEquals(123456789L, restored.telegramBotUserId)
        assertEquals("gist-secret", restored.gistToken)

        val plaintext = String(cipher.open(storage.blob!!), Charsets.UTF_8)
        assertFalse(plaintext.contains(oneTimeCode))
        val disk = String(storage.blob!!, Charsets.ISO_8859_1)
        for (secret in listOf(encodedKey, "activation-secret", wifiToken, "gist-secret", oneTimeCode)) {
            assertFalse(disk.contains(secret))
        }
    }

    @Test
    fun `wifi pairing requires persistent token and rejected save leaves state unchanged`() {
        val storage = MemoryStorage()
        val store = EncryptedPairingStore(storage, TestCipher(SyncKey(ByteArray(32) { 8 })))
        store.loadOrCreate()
        val before = storage.blob!!.copyOf()
        val pair = PairInfo.parse(fullPairCode)

        assertThrows(CoreException::class.java) { store.savePairing(pair) }
        assertThrows(CoreException::class.java) { store.savePairing(pair, "short") }
        assertThrows(CoreException::class.java) { store.savePairing(pair, "x".repeat(31) + "\n") }
        assertArrayEquals(before, storage.blob)
        assertFalse(store.load()!!.isPaired)
    }

    @Test
    fun `wrong key and tampering fail closed without overwriting blob`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 9 }))
        EncryptedPairingStore(storage, cipher).savePairing(PairInfo.parse(fullPairCode), wifiToken)
        val wrongStore = EncryptedPairingStore(storage, TestCipher(SyncKey(ByteArray(32) { 10 })))
        assertThrows(CoreException::class.java) { wrongStore.load() }

        val tampered = storage.blob!!.copyOf()
        tampered[tampered.lastIndex] = (tampered.last().toInt() xor 1).toByte()
        storage.blob = tampered
        assertThrows(CoreException::class.java) { EncryptedPairingStore(storage, cipher).load() }
        assertThrows(CoreException::class.java) { EncryptedPairingStore(storage, cipher).reset() }
        assertArrayEquals(tampered, storage.blob)
    }

    @Test
    fun `reset preserves install identity and rotates node to isolate old channels`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 11 }))
        val store = EncryptedPairingStore(storage, cipher)
        val paired = store.savePairing(PairInfo.parse(fullPairCode), wifiToken)
        val reset = store.reset()

        assertEquals(paired.installId, reset.installId)
        assertNotEquals(paired.nodeId, reset.nodeId)
        assertTrue(PairInfo.validNode(reset.nodeId))
        assertFalse(reset.isPaired)
        assertNull(reset.firmKey())
        assertNull(reset.relay)
        assertNull(reset.activationKey)
        assertNull(reset.wifi)
        assertNull(reset.wifiPairToken)
        assertNull(reset.telegramBotUserId)
        assertNull(reset.gist)
        assertNull(reset.gistToken)
        assertFalse(EncryptedPairingStore(storage, cipher).load()!!.isPaired)
    }

    @Test
    fun `failed atomic write retains previous valid pairing`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 12 }))
        val store = EncryptedPairingStore(storage, cipher)
        store.savePairing(PairInfo.parse("courtmon://pair?k=$encodedKey&g=first"))
        val before = storage.blob!!.copyOf()
        val otherKey = Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32) { 1 })
        val replacement = PairInfo.parse("courtmon://pair?k=$otherKey&g=second")

        assertThrows(CoreException::class.java) { store.savePairing(replacement) }
        assertArrayEquals(before, storage.blob)
        storage.failNextWrite = true
        assertThrows(CoreException::class.java) { store.reset() }
        assertArrayEquals(before, storage.blob)
        val restored = store.load()!!
        assertEquals("first", restored.gist)
        assertArrayEquals(ByteArray(32) { it.toByte() }, restored.firmKey()!!.raw)
    }

    @Test
    fun `invalid versions oversized blobs and diagnostic strings are safe`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 13 }))
        val store = EncryptedPairingStore(storage, cipher)
        val identity = store.loadOrCreate()
        storage.blob = cipher.seal(
            """{"v":2,"install_id":"${identity.installId}","node_id":"${identity.nodeId}"}""".toByteArray(),
        )
        assertThrows(CoreException::class.java) { store.load() }
        storage.blob = ByteArray(EncryptedPairingStore.MAX_SEALED_BYTES + 1)
        assertThrows(CoreException::class.java) { store.load() }

        val state = EncryptedPairingStore(MemoryStorage(), cipher).savePairing(PairInfo.parse(fullPairCode), wifiToken)
        for (secret in listOf(encodedKey, "activation-secret", wifiToken, "gist-secret", oneTimeCode)) {
            assertFalse(state.toString().contains(secret))
        }
        assertTrue(state.toString().contains("paired=true"))
    }

    @Test
    fun `signed access survives encrypted restore and role is reevaluated by current time`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 14 }))
        seedFixtureIdentity(storage, cipher)
        val store = EncryptedPairingStore(storage, cipher)
        val now = Instant.parse("2026-12-23T12:00:00Z")
        val access = SignedDocuments.verifyAccess(
            Fixtures.signed("license_active.json").readText(),
            Fixtures.signed("role.json").readText(),
            fixtureInstallId,
            now,
        )
        store.saveAccess(access, now)

        val restoredStore = EncryptedPairingStore(storage, cipher)
        val restored = restoredStore.load()!!.access(now)
        assertEquals(fixtureInstallId, restored.license.installId)
        assertEquals(fixtureInstallId, restored.role!!.primary)
        val gate = SignedAccessGate(restoredStore) { now }
        gate.require(AccessOperation.VIEW)
        gate.require(AccessOperation.SYNC)
        val expired = Instant.parse("2026-12-30T12:00:00Z")
        assertThrows(ChannelException::class.java) {
            SignedAccessGate(restoredStore) { expired }.require(AccessOperation.SYNC)
        }
        val plaintext = String(cipher.open(storage.blob!!), Charsets.UTF_8)
        assertTrue(plaintext.contains("courtmon-license/1"))
        assertFalse(String(storage.blob!!, Charsets.ISO_8859_1).contains("courtmon-license/1"))

        val withoutRole = SignedDocuments.verifyAccess(
            Fixtures.signed("license_active.json").readText(), null, fixtureInstallId, now,
        )
        store.saveAccess(withoutRole, now)
        assertNull(store.load()!!.access(now).role)
    }

    @Test
    fun `invalid access update or failed write retains prior signed role`() {
        val storage = MemoryStorage()
        val cipher = TestCipher(SyncKey(ByteArray(32) { 15 }))
        seedFixtureIdentity(storage, cipher)
        val store = EncryptedPairingStore(storage, cipher)
        val now = Instant.parse("2026-12-23T12:00:00Z")
        val license = Fixtures.signed("license_active.json").readText()
        val role = Fixtures.signed("role.json").readText()
        val original = SignedDocuments.verifyAccess(license, role, fixtureInstallId, now)
        store.saveAccess(original, now)
        val before = storage.blob!!.copyOf()
        val mismatched = VerifiedAccess(
            original.license,
            original.role,
            license,
            Fixtures.signed("role_other_firm.json").readText(),
        )
        assertThrows(ChannelException::class.java) { store.saveAccess(mismatched, now) }
        assertArrayEquals(before, storage.blob)

        storage.failNextWrite = true
        val withoutRole = SignedDocuments.verifyAccess(license, null, fixtureInstallId, now)
        assertThrows(CoreException::class.java) { store.saveAccess(withoutRole, now) }
        assertArrayEquals(before, storage.blob)
        assertEquals(fixtureInstallId, store.load()!!.access(now).role!!.primary)

        store.reset()
        store.savePairing(PairInfo.parse(fullPairCode), wifiToken)
        val cleared = assertThrows(ChannelException::class.java) { store.load()!!.access(now) }
        assertEquals(ChannelErrorKind.UNAUTHORIZED, cleared.kind)
    }

    private fun seedFixtureIdentity(storage: MemoryStorage, cipher: TestCipher) {
        val state = PairingState(fixtureInstallId, "android-test01", encodedFirmKey = encodedKey)
        val plaintext = MobileJson.encodeToString(PairingStateData.serializer(), state.data()).toByteArray()
        storage.write(cipher.seal(plaintext))
    }

    private class TestCipher(private val key: SyncKey) : PairingCipher {
        override fun seal(plaintext: ByteArray): ByteArray = key.seal(plaintext)
        override fun open(blob: ByteArray): ByteArray = key.open(blob)
    }

    private class MemoryStorage : PairingBlobStorage {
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
}
