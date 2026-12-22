package ru.danchenko.courtmonitor.core

import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatterBuilder
import java.time.format.ResolverStyle
import java.util.Base64
import java.util.Locale
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonPrimitive
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer

/** Проверенная лицензия телефона. signedBlob не включается в диагностический toString. */
class VerifiedLicense internal constructor(
    val firm: String,
    val firmId: Int?,
    val installId: String,
    val paidUntil: Instant?,
    val status: String,
    val lockMode: LicenseLockMode,
    internal val signedBlob: String,
) {
    fun isLocked(now: Instant): Boolean = status == "blocked" || paidUntil == null ||
        now.isAfter(paidUntil.plusSeconds(SignedDocuments.GRACE_SECONDS))

    override fun toString(): String = "VerifiedLicense(firmId=$firmId, lockMode=$lockMode)"
}

/** Подписанное назначение роли; отсутствие worker отличается от недействительного worker. */
class VerifiedRole internal constructor(
    val firmId: Int,
    val primary: String,
    val backup: List<String>,
    val worker: String?,
    val nonce: String,
    val issuedAt: Instant,
    val expires: Instant,
    internal val signedBlob: String,
) {
    override fun toString(): String = "VerifiedRole(firmId=$firmId, expires=$expires)"
}

class VerifiedAccess internal constructor(
    val license: VerifiedLicense,
    val role: VerifiedRole?,
    internal val licenseBlob: String,
    internal val roleBlob: String?,
) {
    fun allows(operation: AccessOperation, now: Instant): Boolean = !license.isLocked(now) ||
        (operation == AccessOperation.VIEW && license.lockMode == LicenseLockMode.SOFT)
}

enum class LicenseLockMode { SOFT, HARD }
enum class AccessOperation { VIEW, SYNC }

/** Единая точка запрета. Транспортные адаптеры не принимают решение о доступе самостоятельно. */
fun interface AccessGate {
    fun require(operation: AccessOperation)
}

/** Каждый вызов заново читает зашифрованный state и проверяет подписи и сроки по текущему времени. */
class SignedAccessGate(
    private val stateProvider: () -> PairingState?,
    private val clock: () -> Instant = { Instant.now() },
) : AccessGate {
    constructor(
        store: EncryptedPairingStore,
        clock: () -> Instant = { Instant.now() },
    ) : this({ store.load() }, clock)

    override fun require(operation: AccessOperation) {
        val state = stateProvider() ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
        val now = clock()
        if (!state.access(now).allows(operation, now)) {
            throw ChannelException(ChannelErrorKind.LICENSE_LOCKED)
        }
    }
}

/** Ed25519 lightweight API работает и на min SDK 26; глобальный JCA provider не регистрируется. */
object SignedDocuments {
    const val GRACE_SECONDS = 5L * 86_400L
    const val ROLE_TTL_SECONDS = 7L * 86_400L
    const val FUTURE_SKEW_SECONDS = 300L
    const val MAX_BLOB_BYTES = 256 * 1024
    private const val MAX_STRING_CHARS = 4096
    private const val MAX_IDENTIFIER_CHARS = 256
    private const val MAX_BACKUP = 64
    private const val MAX_DEPTH = 32
    private const val PUBLIC_KEY_BASE64 = "MCowBQYDK2VwAyEAuwKJ5BU1a9hnita4P+IgOKi4bltdK/MSVPZ9c+m53/0="
    private val publicKey = decodePublicKey()
    private val strictJson = Json {
        ignoreUnknownKeys = false
        isLenient = false
        allowSpecialFloatingPointNumbers = false
    }
    private val spaceDateTime = DateTimeFormatterBuilder()
        .appendPattern("uuuu-MM-dd HH:mm:ss")
        .toFormatter(Locale.ROOT)
        .withResolverStyle(ResolverStyle.STRICT)
    private val isoDateTime = DateTimeFormatterBuilder()
        .appendPattern("uuuu-MM-dd'T'HH:mm:ss")
        .toFormatter(Locale.ROOT)
        .withResolverStyle(ResolverStyle.STRICT)
    private val isoDate = DateTimeFormatterBuilder()
        .appendPattern("uuuu-MM-dd")
        .toFormatter(Locale.ROOT)
        .withResolverStyle(ResolverStyle.STRICT)

    fun verifyLicense(blob: String, installId: String): VerifiedLicense {
        val payload = verifiedPayload(blob)
        if (requiredString(payload, "format") != "courtmon-license/1") invalid()
        val signedInstall = identifier(requiredString(payload, "install_id"))
        if (signedInstall != installId) invalid()
        val firmId = payload["firm_id"]?.let(::positiveInt)
        val paidUntil = payload["paid_until"]?.let { value ->
            val primitive = value as? JsonPrimitive ?: return@let null
            if (!primitive.isString) return@let null
            parseTimestamp(primitive.content)
        }
        val mode = optionalString(payload, "lock_mode")
        return VerifiedLicense(
            firm = optionalString(payload, "firm"),
            firmId = firmId,
            installId = signedInstall,
            paidUntil = paidUntil,
            status = optionalString(payload, "status"),
            lockMode = if (mode == "hard") LicenseLockMode.HARD else LicenseLockMode.SOFT,
            signedBlob = blob,
        )
    }

    fun verifyRole(blob: String, license: VerifiedLicense, now: Instant): VerifiedRole {
        val payload = verifiedPayload(blob)
        if (requiredString(payload, "format") != "courtmon-role/1") invalid()
        val firmId = positiveInt(payload["firm_id"] ?: invalid())
        if (license.firmId == null || firmId != license.firmId) invalid()
        val primary = identifier(requiredString(payload, "primary"))
        val backupValue = payload["backup"] as? JsonArray ?: invalid()
        if (backupValue.size > MAX_BACKUP) invalid()
        val backup = backupValue.map { element ->
            val primitive = element as? JsonPrimitive ?: invalid()
            if (!primitive.isString) invalid()
            identifier(primitive.content)
        }
        if (primary in backup || backup.toSet().size != backup.size) invalid()
        val nonce = requiredString(payload, "nonce")
        val issuedAt = parseTimestamp(requiredString(payload, "issued_at")) ?: invalid()
        val expires = if (payload.containsKey("expires")) {
            parseTimestamp(requiredString(payload, "expires")) ?: invalid()
        } else {
            issuedAt.plusSeconds(ROLE_TTL_SECONDS)
        }
        if (!expires.isAfter(issuedAt) || issuedAt.isAfter(now.plusSeconds(FUTURE_SKEW_SECONDS)) ||
            !now.isBefore(expires)
        ) invalid()
        val worker = if (payload.containsKey("worker")) {
            identifier(requiredString(payload, "worker")).also {
                if (it == primary || it in backup) invalid()
            }
        } else {
            null
        }
        return VerifiedRole(firmId, primary, backup, worker, nonce, issuedAt, expires, blob)
    }

    /** Отсутствие роли допустимо; присутствующий недействительный документ никогда не трактуется как отсутствующий. */
    fun verifyAccess(
        licenseBlob: String?,
        roleBlob: String?,
        installId: String,
        now: Instant,
    ): VerifiedAccess {
        if (licenseBlob == null) throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
        val license = verifyLicense(licenseBlob, installId)
        val role = roleBlob?.let { verifyRole(it, license, now) }
        return VerifiedAccess(license, role, licenseBlob, roleBlob)
    }

    private fun verifiedPayload(blob: String): JsonObject {
        try {
            if (blob.isEmpty() || blob.length > MAX_BLOB_BYTES ||
                blob.toByteArray(Charsets.UTF_8).size > MAX_BLOB_BYTES
            ) invalid()
            checkDepth(blob)
            val envelope = strictJson.parseToJsonElement(blob) as? JsonObject ?: invalid()
            if (envelope.keys != setOf("payload", "sig")) invalid()
            val payload = envelope["payload"] as? JsonObject ?: invalid()
            val signatureElement = envelope["sig"] as? JsonPrimitive ?: invalid()
            if (!signatureElement.isString) invalid()
            val signature = StrictBase64.decode(signatureElement.content, 64)
            if (signature.size != 64) invalid()
            val canonical = PersistentJson.bytes(payload)
            val signer = Ed25519Signer()
            signer.init(false, publicKey)
            signer.update(canonical, 0, canonical.size)
            if (!signer.verifySignature(signature)) invalid()
            return payload
        } catch (error: ChannelException) {
            throw error
        } catch (_: Exception) {
            invalid()
        }
    }

    private fun checkDepth(text: String) {
        var depth = 0
        var quoted = false
        var escaped = false
        for (char in text) {
            if (quoted) {
                when {
                    escaped -> escaped = false
                    char == '\\' -> escaped = true
                    char == '"' -> quoted = false
                }
                continue
            }
            when (char) {
                '"' -> quoted = true
                '{', '[' -> {
                    depth += 1
                    if (depth > MAX_DEPTH) invalid()
                }
                '}', ']' -> {
                    depth -= 1
                    if (depth < 0) invalid()
                }
            }
        }
    }

    private fun parseTimestamp(text: String): Instant? {
        if (text.isEmpty() || text.length > 32) return null
        return try {
            when {
                text.length == 10 -> LocalDate.parse(text, isoDate).atStartOfDay().toInstant(ZoneOffset.UTC)
                text.contains('T') -> LocalDateTime.parse(text, isoDateTime).toInstant(ZoneOffset.UTC)
                else -> LocalDateTime.parse(text, spaceDateTime).toInstant(ZoneOffset.UTC)
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun requiredString(payload: JsonObject, name: String): String {
        val value = payload[name] as? JsonPrimitive ?: invalid()
        if (!value.isString) invalid()
        return boundedString(value.content)
    }

    private fun optionalString(payload: JsonObject, name: String): String {
        val element = payload[name] ?: return ""
        val value = element as? JsonPrimitive ?: invalid()
        if (!value.isString) invalid()
        return boundedString(value.content)
    }

    private fun boundedString(value: String): String {
        if (value.length > MAX_STRING_CHARS) invalid()
        return value
    }

    private fun identifier(value: String): String {
        if (value.isBlank() || value.length > MAX_IDENTIFIER_CHARS) invalid()
        return value
    }

    private fun positiveInt(element: kotlinx.serialization.json.JsonElement): Int {
        val value = element as? JsonPrimitive ?: invalid()
        if (value.isString) invalid()
        val number = value.jsonPrimitive.content.toIntOrNull() ?: invalid()
        if (number <= 0) invalid()
        return number
    }

    private fun decodePublicKey(): Ed25519PublicKeyParameters {
        val der = Base64.getDecoder().decode(PUBLIC_KEY_BASE64)
        val prefix = byteArrayOf(0x30, 0x2a, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70, 0x03, 0x21, 0x00)
        if (der.size != prefix.size + 32 || !prefix.indices.all { der[it] == prefix[it] }) {
            throw IllegalArgumentException("invalid development public key")
        }
        return Ed25519PublicKeyParameters(der.copyOfRange(prefix.size, der.size), 0)
    }

    private fun invalid(): Nothing = throw ChannelException(ChannelErrorKind.INVALID_LICENSE)
}
