package ru.danchenko.courtmonitor.core

import java.time.Instant
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class SignedDocumentsTest {
    private val now = Instant.parse("2026-12-23T12:00:00Z")
    private val installId = "00000000-0000-4000-8000-000000000001"

    @Test
    fun `shared Ed25519 fixtures verify canonical unicode and matching install`() {
        val access = SignedDocuments.verifyAccess(fixture("license_active.json"), fixture("role.json"), installId, now)

        assertEquals("ООО Ромашка", access.license.firm)
        assertEquals(7, access.license.firmId)
        assertEquals(LicenseLockMode.HARD, access.license.lockMode)
        assertEquals(installId, access.license.installId)
        assertEquals(installId, access.role!!.primary)
        assertEquals(2, access.role!!.backup.size)
        assertEquals("00000000-0000-4000-8000-000000000004", access.role!!.worker)
        assertTrue(access.allows(AccessOperation.VIEW, now))
        assertTrue(access.allows(AccessOperation.SYNC, now))
        assertFalse(access.toString().contains(fixture("license_active.json")))

        val tampered = fixture("license_active.json").replace("2027-01-22", "2037-01-22")
        assertInvalidLicense { SignedDocuments.verifyLicense(tampered, installId) }
        assertInvalidLicense { SignedDocuments.verifyLicense(fixture("license_active.json"), "00000000-0000-4000-8000-000000000009") }
        assertInvalidLicense { SignedDocuments.verifyLicense("not json", installId) }
    }

    @Test
    fun `soft lock permits only view while hard and blocked deny every operation`() {
        val soft = SignedDocuments.verifyAccess(fixture("license_soft_expired.json"), null, installId, now)
        assertTrue(soft.license.isLocked(now))
        assertTrue(soft.allows(AccessOperation.VIEW, now))
        assertFalse(soft.allows(AccessOperation.SYNC, now))
        assertNull(soft.role)

        val hard = SignedDocuments.verifyAccess(fixture("license_hard_expired.json"), null, installId, now)
        assertFalse(hard.allows(AccessOperation.VIEW, now))
        assertFalse(hard.allows(AccessOperation.SYNC, now))
        val blocked = SignedDocuments.verifyAccess(fixture("license_blocked.json"), null, installId, now)
        assertFalse(blocked.allows(AccessOperation.VIEW, now))
        assertFalse(blocked.allows(AccessOperation.SYNC, now))

        val softState = PairingState(
            installId,
            "android-test01",
            encodedFirmKey = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
            licenseBlob = fixture("license_soft_expired.json"),
        )
        val softGate = SignedAccessGate({ softState }) { now }
        softGate.require(AccessOperation.VIEW)
        val syncError = assertThrows(ChannelException::class.java) { softGate.require(AccessOperation.SYNC) }
        assertEquals(ChannelErrorKind.LICENSE_LOCKED, syncError.kind)
        val hardState = PairingState(
            installId,
            "android-test01",
            encodedFirmKey = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8",
            licenseBlob = fixture("license_hard_expired.json"),
        )
        val viewError = assertThrows(ChannelException::class.java) {
            SignedAccessGate({ hardState }) { now }.require(AccessOperation.VIEW)
        }
        assertEquals(ChannelErrorKind.LICENSE_LOCKED, viewError.kind)
        val missing = assertThrows(ChannelException::class.java) {
            SignedAccessGate({ null }) { now }.require(AccessOperation.VIEW)
        }
        assertEquals(ChannelErrorKind.UNAUTHORIZED, missing.kind)
    }

    @Test
    fun `role rejects other firm duplicates expiration and excessive future skew`() {
        val license = SignedDocuments.verifyLicense(fixture("license_active.json"), installId)
        assertInvalidLicense { SignedDocuments.verifyRole(fixture("role_other_firm.json"), license, now) }
        assertInvalidLicense { SignedDocuments.verifyRole(fixture("role_duplicate.json"), license, now) }
        assertInvalidLicense { SignedDocuments.verifyRole(fixture("role.json"), license, Instant.parse("2026-12-30T12:00:00Z")) }
        assertInvalidLicense { SignedDocuments.verifyRole(fixture("role.json"), license, Instant.parse("2026-12-23T11:54:59Z")) }
        assertEquals(installId, SignedDocuments.verifyRole(
            fixture("role.json"), license, Instant.parse("2026-12-23T11:55:00Z"),
        ).primary)
    }

    @Test
    fun `strict envelope signature and canonical base64 fail closed`() {
        val original = fixture("license_active.json").trim()
        val envelope = Json.parseToJsonElement(original).jsonObject
        val signature = envelope["sig"]!!.jsonPrimitive.content
        val withUnknown = buildJsonObject {
            put("payload", envelope["payload"]!!)
            put("sig", signature)
            put("extra", true)
        }.toString()
        val badBase64 = buildJsonObject {
            put("payload", envelope["payload"]!!)
            put("sig", signature + "\n")
        }.toString()
        assertInvalidLicense { SignedDocuments.verifyLicense(withUnknown, installId) }
        assertInvalidLicense { SignedDocuments.verifyLicense(badBase64, installId) }
        val excessiveDepth = "{\"payload\":" + "[".repeat(40) + "]".repeat(40) +
            ",\"sig\":" + JsonPrimitive(signature).toString() + "}"
        assertInvalidLicense { SignedDocuments.verifyLicense(excessiveDepth, installId) }
        assertInvalidLicense {
            SignedDocuments.verifyAccess(fixture("license_active.json"), "", installId, now)
        }
    }

    private fun fixture(name: String): String = Fixtures.signed(name).readText()

    private fun assertInvalidLicense(block: () -> Unit) {
        val error = assertThrows(ChannelException::class.java) { block() }
        assertEquals(ChannelErrorKind.INVALID_LICENSE, error.kind)
        assertFalse(error.message.orEmpty().contains("activation-secret"))
    }
}
