package ru.danchenko.courtmonitor.core

import java.time.Instant
import org.junit.Assert.*
import org.junit.Test

class CommercialEntitlementSummaryTest {
    private val now = Instant.parse("2026-12-23T12:00:00Z")
    private val paid = Instant.parse("2027-01-22T12:00:00Z")
    private val install = "00000000-0000-4000-8000-000000000001"
    private val key = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
    private fun fixture(name: String) = Fixtures.signed(name).readText()
    private fun state(license: String?, role: String? = null, installId: String = install) = PairingState(
        installId, "android-summary1", encodedFirmKey = key, licenseBlob = license, roleBlob = role,
    )

    @Test fun `same verified entitlement changes with clock without refresh or write`() {
        val active = state(fixture("license_active.json"))
        val dates = listOf(now, paid, paid.plusSeconds(1), paid.plusSeconds(SignedDocuments.GRACE_SECONDS),
            paid.plusSeconds(SignedDocuments.GRACE_SECONDS + 1))
        val expected = listOf(CommercialEntitlementStatus.ACTIVE, CommercialEntitlementStatus.ACTIVE,
            CommercialEntitlementStatus.GRACE, CommercialEntitlementStatus.GRACE, CommercialEntitlementStatus.LOCKED)
        dates.zip(expected).forEach { (time, status) ->
            val summary = CommercialEntitlementSummary.from(active, time)
            assertEquals(status, summary.status)
            assertEquals(paid, summary.paidUntil)
            assertEquals(status in setOf(CommercialEntitlementStatus.ACTIVE, CommercialEntitlementStatus.GRACE),
                active.access(time).allows(AccessOperation.SYNC, time))
        }
    }

    @Test fun `missing invalid wrong-install and expired role cannot imply access or dates`() {
        assertEquals(CommercialEntitlementStatus.UNPAIRED, CommercialEntitlementSummary.from(null, now).status)
        assertEquals(CommercialEntitlementStatus.UNPAIRED, CommercialEntitlementSummary.from(PairingState.fresh(), now).status)
        for (pair in listOf(state(null) to now, state("invalid") to now,
            state(fixture("license_active.json"), installId = "00000000-0000-4000-8000-000000000009") to now,
            state(fixture("license_active.json"), fixture("role.json")) to Instant.parse("2026-12-30T12:00:00Z"))) {
            val summary = CommercialEntitlementSummary.from(pair.first, pair.second)
            assertEquals(CommercialEntitlementStatus.REFRESH_REQUIRED, summary.status)
            assertNull(summary.paidUntil)
        }
    }

    @Test fun `locked projection matches existing soft hard and blocked gate`() {
        listOf("license_soft_expired.json" to CommercialEntitlementStatus.VIEW_ONLY,
            "license_hard_expired.json" to CommercialEntitlementStatus.LOCKED,
            "license_blocked.json" to CommercialEntitlementStatus.LOCKED).forEach { (fixtureName, expected) ->
            val state = state(fixture(fixtureName))
            val access = state.access(now)
            assertEquals(expected, CommercialEntitlementSummary.from(state, now).status)
            assertFalse(access.allows(AccessOperation.SYNC, now))
            assertEquals(expected == CommercialEntitlementStatus.VIEW_ONLY, access.allows(AccessOperation.VIEW, now))
        }
    }
}
