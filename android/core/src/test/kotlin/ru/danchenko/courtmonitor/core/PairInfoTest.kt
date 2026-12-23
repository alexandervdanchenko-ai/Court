package ru.danchenko.courtmonitor.core

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class PairInfoTest {
    private val encodedKey = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"

    @Test
    fun `raw key and legacy pair are compatible with Python and iOS`() {
        val raw = SyncKey.fromBase64Url(encodedKey)
        assertArrayEquals(ByteArray(32) { it.toByte() }, raw.raw)
        val pair = PairInfo.parse("courtmon://pair?k=$encodedKey&g=abc&t=github_pat_x%2Fy")
        assertEquals(1, pair.version)
        assertEquals("abc", pair.gist)
        assertEquals("github_pat_x/y", pair.token)
        assertNull(pair.relay)
        assertThrows(CoreException::class.java) { PairInfo.parse("courtmon://pair?k=abc") }
    }

    @Test
    fun `relay pair percent decodes values without losing slashes`() {
        val pair = PairInfo.parse(
            "courtmon://pair?v=2&k=$encodedKey&r=https%3A%2F%2Frelay.example%3A8443%2Froot&a=firm%2Fkey%3D&g=legacy123&t=token%2Bpart",
        )
        assertEquals(2, pair.version)
        assertEquals("https://relay.example:8443/root", pair.relay.toString())
        assertEquals("firm/key=", pair.activationKey)
        assertEquals("legacy123", pair.gist)
        assertEquals("token+part", pair.token)
    }

    @Test
    fun `duplicate and insecure relay parameters are rejected`() {
        val code = "courtmon://pair?v=2&k=$encodedKey&r=https%3A%2F%2Frelay.example&a=secret"
        for (duplicate in listOf("k=$encodedKey", "r=https%3A%2F%2Fother.example", "a=other", "v=2")) {
            assertThrows(CoreException::class.java) { PairInfo.parse("$code&$duplicate") }
        }
        assertThrows(CoreException::class.java) {
            PairInfo.parse(code.replace("https%3A%2F%2F", "http%3A%2F%2F"))
        }
        assertThrows(CoreException::class.java) { PairInfo.parse("courtmon://pair?v=2&k=$encodedKey") }
    }

    @Test
    fun `wifi pairing requires all security fields`() {
        val pin = "AB".repeat(32)
        val code = "00112233445566778899aabbccddeeff"
        val pair = PairInfo.parse(
            "courtmon://pair?v=2&k=$encodedKey&h=https%3A%2F%2F192.168.1.20%3A47651&o=$code&fp=$pin&n=pc-node",
        )
        assertEquals("https://192.168.1.20:47651", pair.wifi!!.endpoint.url.toString())
        assertEquals(pin.lowercase(), pair.wifi!!.endpoint.pinnedSpki)
        assertEquals("pc-node", pair.wifi!!.endpoint.pcNode)
        assertEquals(code, pair.wifi!!.code)
        for (missing in listOf("h", "o", "fp", "n")) {
            val broken = "courtmon://pair?v=2&k=$encodedKey&" + listOf(
                "h=https%3A%2F%2F192.168.1.20%3A47651", "o=$code", "fp=$pin", "n=pc-node",
            ).filterNot { it.startsWith("$missing=") }.joinToString("&")
            assertThrows(CoreException::class.java) { PairInfo.parse(broken) }
        }
    }

    @Test
    fun `telegram pair carries only public positive user id`() {
        val pair = PairInfo.parse("courtmon://pair?v=2&k=$encodedKey&tg=123456789")
        assertEquals(123456789L, pair.telegramBotUserId)
        for (invalid in listOf("0", "0123", "-1", "abc", "99999999999999999999")) {
            assertThrows(CoreException::class.java) { PairInfo.parse("courtmon://pair?v=2&k=$encodedKey&tg=$invalid") }
        }
    }

    @Test
    fun `node pin one time code and identifiers are strictly validated`() {
        assertTrue(PairInfo.validNode("pc-node_1"))
        assertFalse(PairInfo.validNode("pc/node"))
        assertFalse(PairInfo.validNode("ab"))
        assertEquals("aa".repeat(32), PairInfo.validSpkiPin("AA".repeat(32)))
        assertNull(PairInfo.validSpkiPin("not-a-pin"))
        assertTrue(PairInfo.validOneTimeCode("00112233445566778899aabbccddeeff"))
        assertTrue(PairInfo.validOneTimeCode("AAECAwQFBgcICQoLDA0ODw"))
        assertFalse(PairInfo.validOneTimeCode("short"))
        assertFalse(PairInfo.validOneTimeCode("AAECAwQFBgcICQoLDA0ODw="))
        assertEquals(32, newGid().length)
    }

    @Test
    fun `relay activation explicitly drops wifi one time code and rejects non relay pairs`() {
        val pin = "ab".repeat(32)
        val oneTimeCode = "00112233445566778899aabbccddeeff"
        val pair = PairInfo.parse(
            "courtmon://pair?v=2&k=$encodedKey&r=https%3A%2F%2Frelay.example%3A8443%2Froot&a=relay-secret" +
                "&h=https%3A%2F%2F192.168.1.20%3A47651&o=$oneTimeCode&fp=$pin&n=pc-node&tg=123456789",
        )

        val relay = pair.forRelayActivation()

        assertArrayEquals(pair.key.raw, relay.key.raw)
        assertEquals(pair.relay, relay.relay)
        assertEquals("relay-secret", relay.activationKey)
        assertEquals(123456789L, relay.telegramBotUserId)
        assertNull(relay.wifi)
        assertFalse(relay.toString().contains(oneTimeCode))
        assertThrows(CoreException::class.java) {
            PairInfo.parse("courtmon://pair?k=$encodedKey").forRelayActivation()
        }
        assertThrows(CoreException::class.java) {
            PairInfo.parse(
                "courtmon://pair?v=2&k=$encodedKey&h=https%3A%2F%2F192.168.1.20%3A47651" +
                    "&o=$oneTimeCode&fp=$pin&n=pc-node",
            ).forRelayActivation()
        }
    }

    @Test
    fun `default diagnostic strings do not expose secret values`() {
        val pair = PairInfo.parse("courtmon://pair?k=$encodedKey&t=very-secret-token")
        assertFalse(pair.toString().contains("very-secret-token"))
        assertFalse(pair.toString().contains(encodedKey))
        assertFalse(pair.key.toString().contains(encodedKey))
    }
}
