package ru.danchenko.courtmonitor.core

import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.Base64
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer

/** Local context from an independently verified phone account binding and approved cabinet key.
 * No raw credential, PC/data grant or production key is introduced here.
 * Pin must be provisioned independently for cabinet purpose, never the existing status key. */
internal data class CommercialCabinetContext(
    val email: String, val deviceId: String, val grantTag: String, val keyId: String,
    val keyFingerprint: String, val generation: String, val issued: Long, val expires: Long
) {
    override fun toString() = "CommercialCabinetContext(redacted)"
}

/** Dormant decoder of server mobile_cabinet_wire.py, distinct from status v1. */
internal object CommercialCabinetWire {
    const val MAX_TIME = 4_102_444_800L
    private val domain = "courtmon-phone-cabinet/1\u0000".toByteArray(Charsets.US_ASCII)
    private val hex = Regex("[0-9a-f]{64}")
    private val fields = setOf("v","audience","key_id","device_id","grant_tag","nonce",
        "email","kind","checked_at","access_until","display_until")
    private fun deny(): Nothing = throw IllegalArgumentException("Cabinet unavailable")
    private fun digest(raw: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(raw)
        .joinToString("") { "%02x".format(it.toInt() and 255) }

    fun checkContext(c: CommercialCabinetContext, now: Long, pinned: ByteArray) {
        if (pinned.size != 32 || !hex.matches(c.keyFingerprint) || digest(pinned) != c.keyFingerprint ||
            !hex.matches(c.grantTag) || !hex.matches(c.generation) ||
            !c.deviceId.matches(Regex("[A-Za-z0-9_-]{16,64}")) ||
            !c.keyId.matches(Regex("[A-Za-z0-9_-]{1,32}")) ||
            c.email.length !in 3..254 || c.email.count { it == '@' } != 1 ||
            c.email.any { it.isWhitespace() || it.isISOControl() } ||
            c.issued < 1 || c.expires > MAX_TIME || now < c.issued || now >= c.expires ||
            c.expires - c.issued !in 1L..30L*86400) deny()
    }

    /** Bounded UTF-8. Re-encoding in insertion order rejects collapsed duplicate keys,
     * alternative escapes and noncanonical numeric spellings before signature evaluation.
     * The eventual server transport must encode this exact JSON shape. */
    private fun parse(raw: ByteArray): JsonObject {
        if (raw.size !in 1..4096) deny()
        val decoded = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(raw)).toString()
        val compact = StringBuilder(decoded.length)
        var depth = 0
        var quoted = false
        var escaped = false
        for (c in decoded) {
            if (quoted) {
                if (escaped) escaped = false
                else if (c == '\\') escaped = true
                else if (c == '"') quoted = false
            } else when (c) {
                '"' -> quoted = true
                '{' -> if (++depth > 2) deny()
                '}' -> if (--depth < 0) deny()
                '[', ']' -> deny()
                ' ', '\r', '\n', '\t' -> continue
            }
            compact.append(c)
        }
        if (quoted || escaped || depth != 0) deny()
        val obj = PersistentJson.json.parseToJsonElement(compact.toString()) as? JsonObject ?: deny()
        if (PersistentJson.json.encodeToString(JsonElement.serializer(),obj) != compact.toString()) deny()
        return obj
    }
    private fun JsonElement?.str(): String =
        (this as? JsonPrimitive)?.takeIf { it.isString }?.content ?: deny()
    private fun JsonElement?.time(): Long =
        (this as? JsonPrimitive)?.takeUnless { it.isString }?.content
            ?.takeIf { it.matches(Regex("[1-9][0-9]{0,9}")) }?.toLongOrNull()?.takeIf { it in 1L..MAX_TIME } ?: deny()

    fun verify(raw: ByteArray, expected: CommercialCabinetContext, nonce: String, now: Long,
               pinned: ByteArray): CommercialBuyerCabinetPresentation.Projection {
        checkContext(expected,now,pinned)
        IndependentPhoneStatusWire.checkNonce(nonce)
        val envelope = parse(raw)
        if (envelope.keys != setOf("payload","sig")) deny()
        val payload = envelope["payload"] as? JsonObject ?: deny()
        if (payload.keys != fields || payload["v"].time() != 1L ||
            payload["audience"].str() != "courtmonitor-commercial-mobile-cabinet" ||
            payload["key_id"].str() != expected.keyId || payload["device_id"].str() != expected.deviceId ||
            payload["nonce"].str() != nonce || payload["email"].str() != expected.email) deny()
        val grant = payload["grant_tag"].str()
        if (!hex.matches(grant) || !MessageDigest.isEqual(grant.toByteArray(Charsets.US_ASCII),
                expected.grantTag.toByteArray(Charsets.US_ASCII))) deny()
        val kind = payload["kind"].str()
        if (kind !in setOf("trial","paid","complimentary")) deny()
        val checked = payload["checked_at"].time()
        val end = payload["access_until"].time()
        val display = payload["display_until"].time()
        if (now < checked || now >= display || display > end || display-checked !in 1L..60L ||
            end-checked !in 1L..30L*86400 || (kind=="complimentary" && end-checked>900L)) deny()
        val encoded = envelope["sig"].str()
        if (encoded.length != 88) deny()
        val signature = Base64.getDecoder().decode(encoded)
        if (signature.size!=64 || Base64.getEncoder().encodeToString(signature)!=encoded) deny()
        val message = domain+PersistentJson.bytes(payload)
        val verifier = Ed25519Signer()
        verifier.init(false,Ed25519PublicKeyParameters(pinned.copyOf(),0))
        verifier.update(message,0,message.size)
        if (!verifier.verifySignature(signature)) deny()
        return CommercialBuyerCabinetPresentation.Projection(expected.email,
            if (kind=="paid") "active" else kind,checked,end,minOf(display,expected.expires))
    }
}

/** Foreground controller. No transport, enrollment, or permission to enable feature. */
internal class CommercialCabinetController(
    private val expected: CommercialCabinetContext, private val current: () -> CommercialCabinetContext?,
    private val now: () -> Long, enabled: Boolean, origin: String, pinned: ByteArray,
    private val nonceFence: IndependentPhoneStatusNonceFence
) {
    private val pin=pinned.copyOf()
    private val presentation=CommercialBuyerCabinetPresentation.start(enabled,origin,expected.email)
    private var lastTime=-1L
    private var pending: IndependentPhoneStatusRequest?=null
    private var epoch=0L
    private fun clear() { epoch++;pending=null;presentation.unavailable() }
    private fun gate(online: Boolean): Long {
        val time=now()
        val actual=current()
        if (!online || actual!=expected || time<lastTime ||
            presentation.state==CommercialBuyerCabinetPresentation.State.REVOKED) {
            if (actual!=expected || time<lastTime) presentation.revoke()
            throw IllegalArgumentException("Cabinet unavailable")
        }
        CommercialCabinetWire.checkContext(expected,time,pin)
        lastTime=time
        return time
    }
    @Synchronized fun begin(nonce: String, online: Boolean): IndependentPhoneStatusRequest {
        clear()
        gate(online)
        nonceFence.claim(nonce)
        return IndependentPhoneStatusRequest(nonce).also { pending=it }
    }
    @Synchronized fun accept(request: IndependentPhoneStatusRequest, raw: ByteArray, online: Boolean): Boolean {
        if (pending!==request) return false
        val attempt=epoch
        pending=null
        presentation.unavailable()
        return try {
            val value=CommercialCabinetWire.verify(raw,expected,request.nonce,gate(online),pin)
            val finished=gate(online)
            if (epoch!=attempt || pending!=null || finished>=value.displayUntil) return false
            presentation.showVerified(value,expected.email,finished)
            presentation.state in setOf(CommercialBuyerCabinetPresentation.State.TRIAL,
                CommercialBuyerCabinetPresentation.State.ACTIVE,CommercialBuyerCabinetPresentation.State.COMPLIMENTARY)
        } catch (_: Exception) { if (epoch==attempt) clear();false }
    }
    /** accessUntil is the phone admission boundary, never the subscription end. */
    class View internal constructor(val state: CommercialBuyerCabinetPresentation.State,
        val email: String?, val accessUntil: Long?, val label: String) {
        override fun toString() = "CommercialCabinetView(redacted)"
    }
    @Synchronized fun display(online: Boolean): View {
        try { presentation.tick(gate(online),expected.email) } catch (_: Exception) { clear() }
        return View(presentation.state,presentation.email,presentation.accessUntil,presentation.label)
    }
    @Synchronized fun cancel()=clear()
}
