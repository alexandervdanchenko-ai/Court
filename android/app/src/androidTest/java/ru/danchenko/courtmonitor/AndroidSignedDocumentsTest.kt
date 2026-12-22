package ru.danchenko.courtmonitor

import android.content.Context
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.AccessOperation
import ru.danchenko.courtmonitor.core.ChannelErrorKind
import ru.danchenko.courtmonitor.core.ChannelException
import ru.danchenko.courtmonitor.core.SignedDocuments

@RunWith(AndroidJUnit4::class)
class AndroidSignedDocumentsTest {
    @Test
    fun androidEd25519VerifiesSharedLicenseAndRoleAndRejectsTampering() {
        // Assets находятся в тестовом APK, а не в target application context.
        val context = InstrumentationRegistry.getInstrumentation().context
        val installId = "00000000-0000-4000-8000-000000000001"
        val now = Instant.parse("2026-12-23T12:00:00Z")
        val license = context.fixture("license_active.json")
        val role = context.fixture("role.json")

        val access = SignedDocuments.verifyAccess(license, role, installId, now)
        assertEquals("ООО Ромашка", access.license.firm)
        assertEquals(installId, access.role!!.primary)
        assertTrue(access.allows(AccessOperation.SYNC, now))

        val tampered = license.replace("2027-01-22", "2037-01-22")
        val error = assertThrows(ChannelException::class.java) {
            SignedDocuments.verifyAccess(tampered, role, installId, now)
        }
        assertEquals(ChannelErrorKind.INVALID_LICENSE, error.kind)
    }

    private fun Context.fixture(name: String): String =
        assets.open(name).bufferedReader(Charsets.UTF_8).use { it.readText() }
}
