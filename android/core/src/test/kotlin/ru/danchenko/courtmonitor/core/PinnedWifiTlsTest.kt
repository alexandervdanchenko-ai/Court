package ru.danchenko.courtmonitor.core

import java.io.File
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.time.Instant
import java.util.Date
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class PinnedWifiTlsTest {
    private val certificate = readCertificate("test_server_cert.der")
    private val pin = sha256(certificate.publicKey.encoded)

    @Test
    fun `test leaf has no san and pinned spki date and server auth are mandatory`() {
        assertNull(certificate.subjectAlternativeNames)
        assertEquals("1.3.6.1.5.5.7.3.1", certificate.extendedKeyUsage.single())
        PinnedWifiTls.validateLeaf(certificate, pin, date("2027-01-01T00:00:00Z"))

        assertThrows(CertificateException::class.java) {
            PinnedWifiTls.validateLeaf(certificate, "00".repeat(32), date("2027-01-01T00:00:00Z"))
        }
        assertThrows(CertificateException::class.java) {
            PinnedWifiTls.validateLeaf(certificate, pin, date("2025-01-01T00:00:00Z"))
        }
        assertThrows(CertificateException::class.java) {
            PinnedWifiTls.validateLeaf(certificate, pin, date("2037-01-01T00:00:00Z"))
        }
    }

    @Test
    fun `certificate without server auth is rejected even with matching pin`() {
        val invalid = readCertificate("test_no_server_auth_cert.der")
        assertEquals(pin, sha256(invalid.publicKey.encoded))
        assertThrows(CertificateException::class.java) {
            PinnedWifiTls.validateLeaf(invalid, pin, date("2027-01-01T00:00:00Z"))
        }
    }

    private fun readCertificate(name: String): X509Certificate {
        val directory = requireNotNull(System.getProperty("courtmon.testTls")) { "test TLS path is not configured" }
        return File(directory, name).inputStream().use {
            CertificateFactory.getInstance("X.509").generateCertificate(it) as X509Certificate
        }
    }

    private fun date(value: String): Date = Date.from(Instant.parse(value))

    private fun sha256(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes).toHex()
}
