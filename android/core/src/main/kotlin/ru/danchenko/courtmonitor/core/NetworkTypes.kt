package ru.danchenko.courtmonitor.core

import java.net.URI
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

enum class ChannelErrorKind(internal val publicMessage: String) {
    NETWORK("Сервер недоступен. Локальные данные и очередь сохранены."),
    UNAUTHORIZED("Ключ или pairing отклонён. Локальные данные и очередь сохранены."),
    ACCESS_DENIED("Доступ запрещён. Локальные данные и очередь сохранены."),
    LICENSE_LOCKED("Лицензия заблокирована. Смена канала не обходит блокировку."),
    INVALID_LICENSE("Сервер вернул недействительную лицензию или роль."),
    JOURNAL_BASE_MISMATCH("Relay сообщил journal_base_mismatch. Пакет остановлен без изменения base_seq."),
    INVALID_RESPONSE("Сервер вернул недействительный ответ."),
    INVALID_SNAPSHOT("Снимок не прошёл проверку SHA-256, AES-GCM или внутренних v2-полей."),
    TOO_LARGE("Ответ сервера превышает допустимый размер."),
    REDIRECT_REJECTED("Redirect с учётными данными запрещён."),
    HTTP_STATUS("Сервер вернул ошибку HTTP. Локальные данные и очередь сохранены."),
}

/** Optional safe classification for the dedicated direct personal-LAN transport.
 * Legacy relay/Wi-Fi callers retain the same kind and public message. */
enum class PersonalLanTransportFailure { TIMEOUT, TLS, CONNECTIVITY }

class ChannelException(
    val kind: ChannelErrorKind,
    val httpStatus: Int? = null,
    val personalLanFailure: PersonalLanTransportFailure? = null,
) : Exception(kind.publicMessage + (httpStatus?.let { " HTTP $it" } ?: ""))

class HttpRequest(
    val url: URI,
    val method: String,
    headers: Map<String, String> = emptyMap(),
    body: ByteArray? = null,
) {
    val headers: Map<String, String> = headers.toMap()
    private val bodyBytes = body?.copyOf()
    val body: ByteArray? get() = bodyBytes?.copyOf()
    override fun toString(): String = "HttpRequest(method=$method)"
}

class HttpResponse(
    val status: Int,
    headers: Map<String, List<String>> = emptyMap(),
    body: ByteArray = ByteArray(0),
) {
    val headers: Map<String, List<String>> = headers.mapValues { it.value.toList() }
    private val bodyBytes = body.copyOf()
    val body: ByteArray get() = bodyBytes.copyOf()

    fun header(name: String): String? = headers.entries.singleOrNull {
        it.key.equals(name, ignoreCase = true)
    }?.value?.singleOrNull()
}

interface HttpTransport {
    fun execute(request: HttpRequest, maxResponseBytes: Int): HttpResponse
}

internal val NetworkJson = Json { ignoreUnknownKeys = true }

internal object NetworkHttp {
    const val SMALL_RESPONSE_BYTES = 2 * 1024 * 1024

    fun endpoint(base: URI, path: String, query: String? = null): URI {
        if (!path.startsWith("/") || path.contains("?") || path.contains("#") || base.query != null) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        }
        val validBase = try {
            PairInfo.validHttpsUrl(base.toString())
        } catch (_: CoreException) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        }
        return try {
            val root = validBase.path.removeSuffix("/")
            URI(validBase.scheme, null, validBase.host, validBase.port, root + path, query, null)
        } catch (_: Exception) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        }
    }

    fun sameOrigin(a: URI, b: URI): Boolean = a.scheme.equals(b.scheme, ignoreCase = true) &&
        a.scheme.equals("https", ignoreCase = true) && a.host.equals(b.host, ignoreCase = true) &&
        (a.port.takeIf { it >= 0 } ?: 443) == (b.port.takeIf { it >= 0 } ?: 443)

    fun perform(transport: HttpTransport, request: HttpRequest, limit: Int = SMALL_RESPONSE_BYTES): HttpResponse {
        val response = try {
            transport.execute(request, limit)
        } catch (error: ChannelException) {
            throw error
        } catch (_: Exception) {
            throw ChannelException(ChannelErrorKind.NETWORK)
        }
        if (response.status in 300..399) throw ChannelException(ChannelErrorKind.REDIRECT_REJECTED, response.status)
        return response
    }

    fun requireSuccess(response: HttpResponse, journalMismatch: Boolean = false) {
        val code = serverCode(response.body)
        if (journalMismatch && code == "journal_base_mismatch") {
            throw ChannelException(ChannelErrorKind.JOURNAL_BASE_MISMATCH, response.status)
        }
        if (code == "license_locked") throw ChannelException(ChannelErrorKind.LICENSE_LOCKED, response.status)
        if (response.status == 401) throw ChannelException(ChannelErrorKind.UNAUTHORIZED, 401)
        if (response.status == 403 || code == "access_denied") {
            throw ChannelException(ChannelErrorKind.ACCESS_DENIED, response.status)
        }
        if (response.status !in 200..299) {
            throw ChannelException(ChannelErrorKind.HTTP_STATUS, response.status)
        }
    }

    fun serverCode(body: ByteArray): String? {
        if (body.size > SMALL_RESPONSE_BYTES) return null
        return try {
            val value = NetworkJson.parseToJsonElement(String(body, Charsets.UTF_8)).jsonObject
            (value["error"] ?: value["code"])?.jsonPrimitive?.contentOrNull
        } catch (_: Exception) {
            null
        }
    }

    fun <T> decode(
        body: ByteArray,
        serializer: kotlinx.serialization.KSerializer<T>,
        maxBytes: Int = SMALL_RESPONSE_BYTES,
    ): T {
        if (body.size > maxBytes) throw ChannelException(ChannelErrorKind.TOO_LARGE)
        return try {
            NetworkJson.decodeFromString(serializer, String(body, Charsets.UTF_8))
        } catch (_: Exception) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        }
    }

    fun request(
        base: URI,
        path: String,
        method: String,
        body: ByteArray? = null,
        query: String? = null,
        authorization: String? = null,
        installId: String? = null,
        idempotencyKey: String? = null,
        accept: String = "application/json",
    ): HttpRequest {
        val headers = linkedMapOf("Accept" to accept)
        if (body != null) headers["Content-Type"] = "application/json"
        if (authorization != null) headers["Authorization"] = "Bearer $authorization"
        if (installId != null) headers["X-CourtMon-Install-Id"] = installId
        if (idempotencyKey != null) headers["Idempotency-Key"] = idempotencyKey
        return HttpRequest(endpoint(base, path, query), method, headers, body)
    }

    fun jsonBody(value: JsonObject): ByteArray = PersistentJson.bytes(value)
}
