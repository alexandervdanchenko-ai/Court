package ru.danchenko.courtmonitor

import android.content.Context
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.ByteArrayOutputStream
import java.io.Closeable
import java.io.InputStream
import java.net.InetAddress
import java.net.URI
import java.net.URLEncoder
import java.security.KeyFactory
import java.security.KeyStore
import java.security.MessageDigest
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.security.spec.PKCS8EncodedKeySpec
import java.util.concurrent.atomic.AtomicReference
import javax.net.ssl.KeyManagerFactory
import javax.net.ssl.SSLContext
import javax.net.ssl.SSLException
import javax.net.ssl.SSLServerSocket
import kotlin.concurrent.thread
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.ChannelErrorKind
import ru.danchenko.courtmonitor.core.ChannelException
import ru.danchenko.courtmonitor.core.HttpsTransport
import ru.danchenko.courtmonitor.core.PairInfo
import ru.danchenko.courtmonitor.core.WifiChannel

@RunWith(AndroidJUnit4::class)
class AndroidNetworkTlsTest {
    private lateinit var context: Context
    private lateinit var certificateBytes: ByteArray
    private lateinit var privateKeyBytes: ByteArray
    private lateinit var pin: String

    @Before
    fun setUp() {
        // Assets находятся в тестовом APK, а не в target application context.
        context = InstrumentationRegistry.getInstrumentation().context
        certificateBytes = asset("test_server_cert.der")
        privateKeyBytes = asset("test_server_key_pkcs8.der")
        val certificate = CertificateFactory.getInstance("X.509").generateCertificate(
            certificateBytes.inputStream(),
        ) as X509Certificate
        pin = MessageDigest.getInstance("SHA-256").digest(certificate.publicKey.encoded).toHex()
    }

    @Test
    fun pinnedHttpsPairSucceedsWithoutSan() {
        val token = "android-instrumented-pair-token-32-chars"
        LoopbackTlsServer(
            certificateBytes, privateKeyBytes, 200,
            """{"pair_token":"$token","pc_node":"pc-android","protocol":2}""".toByteArray(),
        ).use { server ->
            val pairing = pairing(server.port, pin)
            val result = WifiChannel.pair(pairing.wifi!!, "android-network", "Android Test")
            assertEquals(token, result.pairToken)
            assertEquals("pc-android", result.endpoint.pcNode)
            server.await()
            assertTrue(server.requestText.contains("POST /pair HTTP/1.1"))
            assertTrue(server.requestText.lowercase().contains("content-length:"))
            assertTrue(server.requestBody.contains("\"node_id\":\"android-network\""))
        }
    }

    @Test
    fun wrongSpkiPinIsRejectedByRealTlsHandshake() {
        LoopbackTlsServer(certificateBytes, privateKeyBytes, 200, ByteArray(0)).use { server ->
            val pairing = pairing(server.port, pin)
            val error = assertThrows(ChannelException::class.java) {
                WifiChannel.pair(
                    pairing.wifi!!, "android-network", "Android Test",
                    HttpsTransport.wifi("00".repeat(32)),
                )
            }
            assertEquals(ChannelErrorKind.NETWORK, error.kind)
            assertFalse(error.message.orEmpty().contains("00".repeat(32)))
            server.await(allowHandshakeFailure = true)
        }
    }

    @Test
    fun redirectWithPairingCredentialsIsRejected() {
        LoopbackTlsServer(
            certificateBytes, privateKeyBytes, 302, ByteArray(0),
            "Location: https://example.invalid/collect\r\n",
        ).use { server ->
            val pairing = pairing(server.port, pin)
            val error = assertThrows(ChannelException::class.java) {
                WifiChannel.pair(pairing.wifi!!, "android-network", "Android Test")
            }
            assertEquals(ChannelErrorKind.REDIRECT_REJECTED, error.kind)
            server.await()
            assertEquals(1, server.acceptedConnections)
        }
    }

    private fun asset(name: String): ByteArray = context.assets.open("test_tls/$name").use { it.readBytes() }

    private fun pairing(port: Int, spki: String): PairInfo {
        val host = URLEncoder.encode("https://127.0.0.1:$port", "UTF-8")
        return PairInfo.parse(
            "courtmon://pair?k=$TEST_KEY&v=2&h=$host&o=${"ab".repeat(16)}&fp=$spki&n=pc-android",
        )
    }

    private fun ByteArray.toHex(): String = joinToString("") { "%02x".format(it.toInt() and 0xff) }

    /** Одноразовый loopback TLS endpoint; его keypair является только committed test fixture. */
    private class LoopbackTlsServer(
        certificate: ByteArray,
        privateKey: ByteArray,
        status: Int,
        responseBody: ByteArray,
        extraHeaders: String = "",
    ) : Closeable {
        private val certificate = CertificateFactory.getInstance("X.509").generateCertificate(
            certificate.inputStream(),
        ) as X509Certificate
        private val key = KeyFactory.getInstance("EC").generatePrivate(PKCS8EncodedKeySpec(privateKey))
        private val keyStore = KeyStore.getInstance("PKCS12").apply {
            load(null, null)
            setKeyEntry("test-only", key, CharArray(0), arrayOf(this@LoopbackTlsServer.certificate))
        }
        private val keyManagers = KeyManagerFactory.getInstance(KeyManagerFactory.getDefaultAlgorithm()).apply {
            init(keyStore, CharArray(0))
        }.keyManagers
        private val sslContext = SSLContext.getInstance("TLS").apply { init(keyManagers, null, null) }
        private val serverSocket = sslContext.serverSocketFactory.createServerSocket(
            0, 1, InetAddress.getByName("127.0.0.1"),
        ) as SSLServerSocket
        private val failure = AtomicReference<Throwable?>()

        val port: Int = serverSocket.localPort
        @Volatile var requestText: String = ""
            private set
        @Volatile var requestBody: String = ""
            private set
        @Volatile var acceptedConnections: Int = 0
            private set

        private val worker = thread(name = "courtmon-test-tls", isDaemon = true) {
            try {
                serverSocket.accept().use { socket ->
                    acceptedConnections += 1
                    socket.soTimeout = 5_000
                    val input = socket.getInputStream()
                    val headerBytes = readHeaders(input)
                    requestText = String(headerBytes, Charsets.ISO_8859_1)
                    val length = requestText.lines().single {
                        it.startsWith("Content-Length:", ignoreCase = true)
                    }.substringAfter(':').trim().toInt()
                    requestBody = String(readExact(input, length), Charsets.UTF_8)
                    socket.getOutputStream().use { output ->
                        output.write(
                            "HTTP/1.1 $status TEST\r\nContent-Type: application/json\r\n".toByteArray(),
                        )
                        output.write(extraHeaders.toByteArray())
                        output.write("Content-Length: ${responseBody.size}\r\nConnection: close\r\n\r\n".toByteArray())
                        output.write(responseBody)
                        output.flush()
                    }
                }
            } catch (error: Throwable) {
                failure.set(error)
            } finally {
                serverSocket.close()
            }
        }

        fun await(allowHandshakeFailure: Boolean = false) {
            worker.join(10_000)
            assertFalse("TLS test server did not finish", worker.isAlive)
            failure.get()?.let {
                if (!allowHandshakeFailure || it !is SSLException) throw AssertionError("Loopback TLS failed", it)
            }
        }

        override fun close() {
            serverSocket.close()
            worker.join(10_000)
        }

        private fun readHeaders(input: InputStream): ByteArray {
            val output = ByteArrayOutputStream()
            while (output.size() <= 16 * 1024) {
                val value = input.read()
                if (value < 0) throw SSLException("Unexpected EOF before HTTP headers")
                output.write(value)
                val bytes = output.toByteArray()
                val size = bytes.size
                if (size >= 4 && bytes[size - 4] == 13.toByte() && bytes[size - 3] == 10.toByte() &&
                    bytes[size - 2] == 13.toByte() && bytes[size - 1] == 10.toByte()
                ) return bytes
            }
            throw SSLException("HTTP headers exceed test limit")
        }

        private fun readExact(input: InputStream, length: Int): ByteArray {
            val result = ByteArray(length)
            var offset = 0
            while (offset < length) {
                val count = input.read(result, offset, length - offset)
                if (count < 0) throw SSLException("Unexpected EOF in HTTP body")
                offset += count
            }
            return result
        }
    }

    companion object {
        private const val TEST_KEY = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
    }
}
