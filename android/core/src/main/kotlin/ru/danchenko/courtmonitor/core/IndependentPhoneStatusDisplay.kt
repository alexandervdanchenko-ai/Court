package ru.danchenko.courtmonitor.core

import java.security.MessageDigest
import java.util.Base64
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/** Display only. Never grants data, payment, node or desktop authority. */
enum class IndependentPhoneStatusKind { UNKNOWN, UNKNOWN_OFFLINE, CONFIRMED }

class IndependentPhoneStatusView internal constructor(
    val kind: IndependentPhoneStatusKind,
    val checkedAt: Long? = null,
    val accessUntil: Long? = null,
) {
    /** Renderer also checks the clock; a stale display object is not proof. */
    fun kindAt(now: Long): IndependentPhoneStatusKind =
        if (kind == IndependentPhoneStatusKind.CONFIRMED &&
            (checkedAt == null || accessUntil == null || now < checkedAt || now >= accessUntil))
            IndependentPhoneStatusKind.UNKNOWN else kind

    override fun toString() = "IndependentPhoneStatusView(redacted)"

    companion object {
        fun unknown() = IndependentPhoneStatusView(IndependentPhoneStatusKind.UNKNOWN)
        fun offline() = IndependentPhoneStatusView(IndependentPhoneStatusKind.UNKNOWN_OFFLINE)
    }
}

/**
 * LOCAL context only, from a future independently verified consent/device
 * handshake. Existing page Admission supplies opaque scope and generation;
 * status does NOT grant page admission. No raw bearer accepted or stored.
 * expectedGrantTag is the existing status/1 domain digest supplied by the
 * secure future verifier, not copied from the response.
 */
internal data class IndependentPhoneStatusContext(
    val admission: SharedLinkPageReceiver.Admission,
    val deviceId: String,
    val expectedGrantTag: String,
    val keyId: String,
) {
    override fun toString() = "IndependentPhoneStatusContext(redacted)"
}

internal class IndependentPhoneStatusRequest internal constructor(val nonce: String) {
    override fun toString() = "IndependentPhoneStatusRequest(redacted)"
}

/** Shared across local rekey/re-pair; never a durable server nonce store. */
internal class IndependentPhoneStatusNonceFence {
    private val seen = mutableSetOf<String>()
    @Synchronized fun claim(nonce: String) {
        IndependentPhoneStatusWire.checkNonce(nonce)
        if (!seen.add(nonce)) IndependentPhoneStatusWire.deny()
    }
}

/** Existing dormant server mobile_status.py v1, no new payload or key loader. */
internal object IndependentPhoneStatusWire {
    const val MAX_BYTES = 4096
    const val MAX_TIME = 4_102_444_800L
    const val TTL = 60L
    private val hex = Regex("[0-9a-f]{64}")
    private val device = Regex("[A-Za-z0-9_-]{16,64}")
    private val keyId = Regex("[A-Za-z0-9_-]{1,32}")
    private val nonce = Regex("[A-Za-z0-9_-]{22}")
    private val unsigned = Regex("[1-9][0-9]{0,9}")
    private val fields = setOf("v","audience","key_id","device_id","grant_tag","nonce","checked_at","access_until")

    internal fun deny(): Nothing = throw IllegalArgumentException("Phone status not confirmed")

    fun checkNonce(value: String) {
        if (!nonce.matches(value)) deny()
        try {
            val bytes = Base64.getUrlDecoder().decode(value + "==")
            if (bytes.size != 16 || Base64.getUrlEncoder().withoutPadding().encodeToString(bytes) != value) deny()
        } catch (_: IllegalArgumentException) { deny() }
    }

    fun checkContext(expected: IndependentPhoneStatusContext, current: () -> IndependentPhoneStatusContext?, now: Long) {
        val a = expected.admission
        if (!a.consent || a.role != 1 || !hex.matches(a.accountScope) || !hex.matches(a.sessionDigest) ||
            !hex.matches(a.deviceDigest) || !hex.matches(a.generation) ||
            !hex.matches(expected.expectedGrantTag) || !device.matches(expected.deviceId) ||
            !keyId.matches(expected.keyId) || a.issued < 1L || a.expires > MAX_TIME ||
            now < a.issued || now >= a.expires || a.expires - a.issued !in 1L..900L ||
            current() != expected) deny()
    }

    /**
     * Parse only bounded ASCII objects. Removing spaces outside strings and
     * comparing the insertion-order re-encoding detects duplicate keys even
     * when the library's parser would otherwise keep only the last value.
     * Do not canonicalize a collapsed duplicate-key object for verification.
     */
    private fun parse(raw: ByteArray): JsonObject {
        if (raw.size !in 1..MAX_BYTES) deny()
        val compact = StringBuilder(raw.size)
        var depth = 0
        var quoted = false
        for (byte in raw) {
            val c = byte.toInt()
            if (c !in 32..126 || c == 92) deny()
            if (c == 34) quoted = !quoted
            else if (!quoted) when (c) {
                123 -> if (++depth > 2) deny()
                125 -> if (--depth < 0) deny()
                91, 93 -> deny()
                32 -> continue
            }
            compact.append(c.toChar())
        }
        if (quoted || depth != 0) deny()
        return try {
            val obj = PersistentJson.json.parseToJsonElement(compact.toString()) as? JsonObject ?: deny()
            val exact = PersistentJson.json.encodeToString(JsonElement.serializer(), obj)
            if (exact != compact.toString()) deny()
            obj
        } catch (_: Exception) { deny() }
    }

    private fun JsonElement?.string(): String =
        (this as? JsonPrimitive)?.takeIf { it.isString }?.content ?: deny()
    private fun JsonElement?.time(): Long =
        (this as? JsonPrimitive)?.takeUnless { it.isString }?.content
            ?.takeIf(unsigned::matches)?.toLongOrNull()?.takeIf { it in 1L..MAX_TIME } ?: deny()

    /** verifier must be independently pinned to expected.keyId; no default. */
    fun verify(raw: ByteArray, expected: IndependentPhoneStatusContext, requestNonce: String,
               now: Long, verifier: (ByteArray, ByteArray) -> Boolean): Pair<Long, Long> {
        checkNonce(requestNonce)
        val envelope = parse(raw)
        if (envelope.keys != setOf("payload","sig")) deny()
        val payload = envelope["payload"] as? JsonObject ?: deny()
        if (payload.keys != fields || payload["v"].time() != 1L ||
            payload["audience"].string() != "courtmonitor-commercial-mobile" ||
            payload["key_id"].string() != expected.keyId || payload["device_id"].string() != expected.deviceId ||
            payload["nonce"].string() != requestNonce) deny()
        val grant = payload["grant_tag"].string()
        if (!hex.matches(grant) || !MessageDigest.isEqual(grant.toByteArray(Charsets.US_ASCII),
                expected.expectedGrantTag.toByteArray(Charsets.US_ASCII))) deny()
        val checked = payload["checked_at"].time()
        val until = payload["access_until"].time()
        if (now < checked || now >= until || until - checked !in 1L..TTL) deny()
        val encoded = envelope["sig"].string()
        val signature = try {
            if (encoded.length != 88) deny()
            Base64.getDecoder().decode(encoded)
        } catch (_: IllegalArgumentException) { deny() }
        if (signature.size != 64 || Base64.getEncoder().encodeToString(signature) != encoded) deny()
        val valid = try { verifier(PersistentJson.bytes(payload), signature) } catch (_: Exception) { deny() }
        if (!valid) deny()
        return checked to until
    }
}

/**
 * Foreground-serialized controller. No network, signer, persistence or
 * permissions. Current context and verifier must be trusted independently.
 */
internal class IndependentPhoneStatusController(
    private val expected: IndependentPhoneStatusContext,
    private val current: () -> IndependentPhoneStatusContext?,
    private val now: () -> Long,
    private val verifier: (ByteArray, ByteArray) -> Boolean,
    private val nonceFence: IndependentPhoneStatusNonceFence,
) {
    private var lastTime = -1L
    private var epoch = 0L
    private var pending: IndependentPhoneStatusRequest? = null
    private var shown = IndependentPhoneStatusView.unknown()

    private fun clear() {
        epoch += 1
        pending = null
        shown = IndependentPhoneStatusView.unknown()
    }
    private fun gate(online: Boolean): Long {
        if (!online) IndependentPhoneStatusWire.deny()
        val time = now()
        if (time < lastTime) IndependentPhoneStatusWire.deny()
        IndependentPhoneStatusWire.checkContext(expected,current,time)
        lastTime = time
        return time
    }

    fun begin(nonce: String, online: Boolean): IndependentPhoneStatusRequest {
        clear()
        try {
            gate(online)
            nonceFence.claim(nonce)
            return IndependentPhoneStatusRequest(nonce).also { pending = it }
        } catch (_: Exception) {
            clear()
            IndependentPhoneStatusWire.deny()
        }
    }

    fun accept(request: IndependentPhoneStatusRequest, raw: ByteArray, online: Boolean): Boolean {
        if (pending !== request) return false
        val attempt = epoch
        pending = null  // spend before parsing/signature validation
        shown = IndependentPhoneStatusView.unknown()
        return try {
            val start = gate(online)
            val (checked, signedUntil) = IndependentPhoneStatusWire.verify(raw,expected,request.nonce,start,verifier)
            val finished = gate(online)
            val end = minOf(signedUntil,expected.admission.expires)
            if (finished < checked || finished >= end) IndependentPhoneStatusWire.deny()
            if (epoch != attempt || pending != null) return false
            shown = IndependentPhoneStatusView(IndependentPhoneStatusKind.CONFIRMED,checked,end)
            true
        } catch (_: Exception) {
            if (epoch == attempt) clear()
            false
        }
    }

    fun display(online: Boolean): IndependentPhoneStatusView {
        if (!online) {
            clear()
            return IndependentPhoneStatusView.offline()
        }
        return try {
            val time = gate(online)
            if (shown.kindAt(time) != IndependentPhoneStatusKind.CONFIRMED) shown = IndependentPhoneStatusView.unknown()
            shown
        } catch (_: Exception) {
            clear()
            IndependentPhoneStatusView.unknown()
        }
    }
}
