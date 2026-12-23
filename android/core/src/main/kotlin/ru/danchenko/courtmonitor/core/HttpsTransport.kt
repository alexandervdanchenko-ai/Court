package ru.danchenko.courtmonitor.core

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.net.Proxy
import java.net.SocketTimeoutException
import javax.net.ssl.SSLException
import javax.net.ssl.HttpsURLConnection

/** Classify by exception TYPE only; exception messages and causes may carry secrets. */
internal fun classifyPersonalLanFailure(error:Exception):PersonalLanTransportFailure = when(error) {
    is SocketTimeoutException -> PersonalLanTransportFailure.TIMEOUT
    is SSLException -> PersonalLanTransportFailure.TLS
    else -> PersonalLanTransportFailure.CONNECTIVITY
}

/** HTTPS без внешних HTTP-зависимостей. Redirect, cache, implicit gzip и неограниченное чтение запрещены. */
class HttpsTransport private constructor(private val pinnedTls: PinnedSslConfig?, private val direct:Boolean=false) : HttpTransport {
    override fun execute(request: HttpRequest, maxResponseBytes: Int): HttpResponse {
        if (maxResponseBytes < 0 || request.url.scheme != "https" || request.url.host.isNullOrEmpty() ||
            request.url.userInfo != null || request.url.fragment != null || request.method !in setOf("GET", "POST")
        ) throw ChannelException(ChannelErrorKind.NETWORK)

        val connection = try {
            (if(direct)request.url.toURL().openConnection(Proxy.NO_PROXY) else request.url.toURL().openConnection()) as? HttpsURLConnection
                ?: throw ChannelException(ChannelErrorKind.NETWORK)
        } catch (error: ChannelException) {
            throw error
        } catch (error: Exception) {
            throw networkFailure(error)
        }

        try {
            connection.instanceFollowRedirects = false
            connection.connectTimeout = TIMEOUT_MS
            connection.readTimeout = TIMEOUT_MS
            connection.useCaches = false
            connection.defaultUseCaches = false
            connection.doInput = true
            connection.requestMethod = request.method
            connection.setRequestProperty("Accept-Encoding", "identity")
            connection.setRequestProperty("Cache-Control", "no-store")
            pinnedTls?.let {
                connection.sslSocketFactory = it.socketFactory
                connection.hostnameVerifier = it.hostnameVerifier
            }
            for ((name, value) in request.headers) {
                if (!HEADER_NAME.matches(name) || value.contains('\r') || value.contains('\n')) {
                    throw ChannelException(ChannelErrorKind.NETWORK)
                }
                connection.setRequestProperty(name, value)
            }

            val body = request.body
            if (body != null) {
                connection.doOutput = true
                connection.setFixedLengthStreamingMode(body.size)
                connection.outputStream.use { it.write(body) }
            }

            val status = connection.responseCode
            val headers = responseHeaders(connection)
            if (status in 300..399) return HttpResponse(status, headers)

            val lengths = headerValues(connection, "Content-Length")
            if (lengths.size > 1) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, status)
            lengths.singleOrNull()?.let {
                val length = it.toLongOrNull()
                if (length == null || length < 0 || length.toString() != it) {
                    throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, status)
                }
                if (length > maxResponseBytes) throw ChannelException(ChannelErrorKind.TOO_LARGE, status)
            }
            if (headerValues(connection, "Content-Encoding").any { !it.equals("identity", ignoreCase = true) }) {
                throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, status)
            }

            val stream = if (status >= 400) connection.errorStream else connection.inputStream
            val responseBody = stream?.use { readBounded(it, maxResponseBytes, status) } ?: ByteArray(0)
            return HttpResponse(status, headers, responseBody)
        } catch (error: ChannelException) {
            throw error
        } catch (error: Exception) {
            // TLS/HTTP-стек не попадает в сообщение: там могут быть URL, сертификаты или локальные адреса.
            throw networkFailure(error)
        } finally {
            connection.disconnect()
        }
    }

    private fun networkFailure(error:Exception,status:Int?=null)=ChannelException(
        ChannelErrorKind.NETWORK,status,if(direct)classifyPersonalLanFailure(error) else null
    )

    private fun responseHeaders(connection: HttpsURLConnection): Map<String, List<String>> = try {
        connection.headerFields.entries.filter { !it.key.isNullOrBlank() }
            .associate { it.key to it.value.orEmpty().toList() }
    } catch (_: Exception) {
        throw ChannelException(ChannelErrorKind.NETWORK)
    }

    private fun headerValues(connection: HttpsURLConnection, name: String): List<String> =
        connection.headerFields.entries.filter { it.key?.equals(name, ignoreCase = true) == true }
            .flatMap { it.value.orEmpty() }

    private fun readBounded(stream: InputStream, limit: Int, status: Int): ByteArray {
        val output = ByteArrayOutputStream(minOf(limit, 8192))
        val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
        while (true) {
            val count = try {
                stream.read(buffer)
            } catch (error: IOException) {
                throw networkFailure(error,status)
            }
            if (count < 0) break
            if (count == 0) continue
            if (output.size().toLong() + count > limit) throw ChannelException(ChannelErrorKind.TOO_LARGE, status)
            output.write(buffer, 0, count)
        }
        return output.toByteArray()
    }

    companion object {
        private const val TIMEOUT_MS = 30_000
        private val HEADER_NAME = Regex("[!#$%&'*+.^_`|~0-9A-Za-z-]+")

        fun relay(): HttpsTransport = HttpsTransport(null)

        fun wifi(pinnedSpki: String): HttpsTransport = HttpsTransport(PinnedWifiTls.config(pinnedSpki))

        fun personalLan(pinnedSpki: String): HttpsTransport = HttpsTransport(PinnedWifiTls.config(pinnedSpki),direct=true)
    }
}
