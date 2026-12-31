package ru.danchenko.courtmonitor.core

import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateException
import java.security.cert.X509Certificate
import java.util.Date
import javax.net.ssl.HostnameVerifier
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLSocketFactory
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

internal data class PinnedSslConfig(
    val socketFactory: SSLSocketFactory,
    val hostnameVerifier: HostnameVerifier,
)

/** Pinned leaf заменяет hostname для локального DHCP-адреса, но не отменяет chain/date/serverAuth. */
object PinnedWifiTls {
    internal const val SERVER_AUTH_OID = "1.3.6.1.5.5.7.3.1"

    internal fun config(pinnedSpki: String): PinnedSslConfig {
        val pin = PairInfo.validSpkiPin(pinnedSpki) ?: throw CoreException.badKey()
        val trust = PinnedWifiTrustManager(pin)
        val context = SSLContext.getInstance("TLS")
        context.init(null, arrayOf(trust), null)
        return PinnedSslConfig(
            context.socketFactory,
            HostnameVerifier { _, session ->
                try {
                    val leaf = session.peerCertificates.firstOrNull() as? X509Certificate ?: return@HostnameVerifier false
                    validateLeaf(leaf, pin)
                    true
                } catch (_: Exception) {
                    false
                }
            },
        )
    }

    internal fun validateLeaf(leaf: X509Certificate, pin: String, now: Date = Date()) {
        val expected = PairInfo.validSpkiPin(pin) ?: throw CertificateException("invalid pin")
        leaf.checkValidity(now)
        if (leaf.extendedKeyUsage?.contains(SERVER_AUTH_OID) != true) {
            throw CertificateException("serverAuth is required")
        }
        val actual = MessageDigest.getInstance("SHA-256").digest(leaf.publicKey.encoded).toHex()
        if (!MessageDigest.isEqual(actual.toByteArray(), expected.toByteArray())) {
            throw CertificateException("SPKI mismatch")
        }
    }
}

private class PinnedWifiTrustManager(private val pin: String) : X509TrustManager {
    override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        if (chain.isNullOrEmpty() || authType.isNullOrBlank()) throw CertificateException("empty TLS chain")
        val leaf = chain[0]
        PinnedWifiTls.validateLeaf(leaf, pin)
        try {
            // Только предъявленный pinned leaf становится trust anchor; пользовательские CA не добавляются.
            val store = KeyStore.getInstance(KeyStore.getDefaultType())
            store.load(null, null)
            store.setCertificateEntry("pinned-leaf", leaf)
            val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            factory.init(store)
            val delegate = factory.trustManagers.filterIsInstance<X509TrustManager>().singleOrNull()
                ?: throw CertificateException("pinned trust manager unavailable")
            delegate.checkServerTrusted(chain, authType)
        } catch (error: CertificateException) {
            throw error
        } catch (error: Exception) {
            throw CertificateException("pinned TLS validation failed", error)
        }
    }

    override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
        throw CertificateException("client authentication is not supported")
    }

    override fun getAcceptedIssuers(): Array<X509Certificate> = emptyArray()
}
