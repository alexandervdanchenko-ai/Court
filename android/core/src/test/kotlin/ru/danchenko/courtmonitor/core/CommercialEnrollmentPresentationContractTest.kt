package ru.danchenko.courtmonitor.core

import java.nio.ByteBuffer
import java.security.MessageDigest
import java.util.Base64
import java.util.UUID
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.*
import org.junit.Test

/**
 * TEST-ONLY presentation contract. No production verifier, transport, QR
 * scanner, persisted grant, device key, PC command execution, or UI enablement.
 * Synthetic page admission is separate from the endpoint pairing fixture.
 */
private class EnrollmentPreview {
    enum class Phase { EMPTY, PARSED_UNVERIFIED, WAITING_OWNER, CONFIRMED_NO_DATA, FIXTURE_PAGE, EXPIRED, REVOKED }
    enum class Check { NONE, WAITING, CONFIRMATION_REQUIRED, RUNNING, COMPLETE, DECLINED, EXPIRED, REVOKED, RATE_LIMITED, FAILED }
    data class Offer(val digest: String, val pair: String, val generation: String, val issued: Long, val expires: Long, val grantExpires: Long)
    data class Receipt(val digest: String, val pair: String, val generation: String, val account: String,
                       val pcConsent: Boolean, val phoneConsent: Boolean, val ackChecked: Boolean,
                       val observed: Long, val expires: Long)
    data class CheckStatus(val command: String, val account: String, val generation: String, val status: Check, val observed: Long)
    var phase = Phase.EMPTY
        private set
    var check = Check.NONE
        private set
    var offer: Offer? = null
        private set
    private var receipt: Receipt? = null
    private var command: String? = null
    private var checkObserved = -1L
    private var checkExpiry = -1L
    private var view: SharedLinkPageReceiver.View? = null
    val stagedCount: Int get() = view?.links?.size ?: 0
    private fun hex(bytes: ByteArray) = bytes.joinToString("") { (it.toInt() and 255).toString(16).padStart(2, '0') }
    private fun deny(): Nothing = throw IllegalArgumentException("Synthetic pairing preview rejected")
    fun parseDemoCode(code: String, now: Long) {
        if (phase != Phase.EMPTY || !code.startsWith("cm-e2e1:") || code.length != 482) deny()
        val encoded = code.removePrefix("cm-e2e1:")
        if (!encoded.matches(Regex("[A-Za-z0-9_-]{474}"))) deny()
        val raw = try { Base64.getUrlDecoder().decode(encoded) } catch (_: IllegalArgumentException) { deny() }
        if (raw.size != 355 || Base64.getUrlEncoder().withoutPadding().encodeToString(raw) != encoded) deny()
        val b = ByteBuffer.wrap(raw)
        fun take(n: Int) = ByteArray(n).also { b.get(it) }
        if (!take(5).contentEquals("CMPO1".toByteArray(Charsets.US_ASCII))) deny()
        val pair = hex(take(16)); val generation = hex(take(16)); if (pair == generation) deny()
        take(32) // public ephemeral contribution; no secret is retained/displayed
        val issued = b.long; val expires = b.long; val grant = b.long
        if (issued <= 0 || issued > now || now >= expires || expires - issued > 300 || grant < expires || grant - issued > 900) deny()
        offer = Offer(hex(MessageDigest.getInstance("SHA-256").digest(raw)), pair, generation, issued, expires, grant)
        phase = Phase.PARSED_UNVERIFIED // structural parse never verifies a signature or pairs a device
    }
    fun waitForOwner(now: Long) {
        val current = offer ?: deny()
        if (phase != Phase.PARSED_UNVERIFIED || now >= current.expires) deny()
        phase = Phase.WAITING_OWNER
    }
    fun acceptSyntheticReceipt(value: Receipt, now: Long) {
        val current = offer ?: deny()
        if (phase != Phase.WAITING_OWNER || now >= current.expires || value.digest != current.digest ||
            value.pair != current.pair || value.generation != current.generation ||
            !value.account.matches(Regex("[0-9a-f]{64}")) || !value.pcConsent || !value.phoneConsent || !value.ackChecked ||
            value.observed < current.issued || value.observed > now || now >= value.expires || value.expires > current.grantExpires) deny()
        // This is a fake receipt from the unit fixture, not a production proof.
        receipt = value; phase = Phase.CONFIRMED_NO_DATA
    }
    fun stageSyntheticReceiver(admission: SharedLinkPageReceiver.Admission, current: () -> SharedLinkPageReceiver.Admission?,
                               now: () -> Long, fetch: (String?) -> SharedLinkPageReceiver.VerifiedReply) {
        val pair = receipt ?: deny()
        if (phase !in setOf(Phase.CONFIRMED_NO_DATA, Phase.FIXTURE_PAGE) || now() >= pair.expires ||
            admission.accountScope != pair.account) deny()
        // Separate explicit test admission for server-readable page/1, never derived from QR.
        try {
            val result = SharedLinkPageReceiver.readComplete(admission,
                { if (receipt == pair && now() < pair.expires) current() else null }, now, view, fetch)
            if (receipt != pair || now() >= pair.expires) deny()
            view = result.view; phase = Phase.FIXTURE_PAGE
        } catch (error: IllegalArgumentException) {
            view = null
            if (phase != Phase.REVOKED && phase != Phase.EXPIRED) phase = Phase.CONFIRMED_NO_DATA
            throw error
        }
    }
    fun requestSyntheticPcCheck(id: String, now: Long, expires: Long) {
        val pair = receipt ?: deny()
        val canonical = try { UUID.fromString(id).toString() == id } catch (_: Exception) { false }
        if (phase !in setOf(Phase.CONFIRMED_NO_DATA, Phase.FIXTURE_PAGE) || check != Check.NONE ||
            now >= pair.expires || expires <= now || expires > pair.expires || expires - now > 900 || !canonical) deny()
        // Fixed action check_cases_on_pc; no arbitrary command arguments.
        command = id; check = Check.WAITING; checkObserved = now; checkExpiry = expires
    }
    fun acceptSyntheticPcStatus(status: CheckStatus, now: Long) {
        val pair = receipt ?: deny()
        if (status.command != command || status.account != pair.account || status.generation != pair.generation ||
            status.observed <= checkObserved || status.observed > now || now >= pair.expires ||
            (now >= checkExpiry && check != Check.RUNNING)) deny()
        val permitted = when (check) {
            Check.WAITING -> setOf(Check.CONFIRMATION_REQUIRED, Check.EXPIRED, Check.REVOKED, Check.RATE_LIMITED, Check.DECLINED, Check.FAILED)
            Check.CONFIRMATION_REQUIRED -> setOf(Check.RUNNING, Check.DECLINED, Check.EXPIRED, Check.REVOKED, Check.RATE_LIMITED, Check.FAILED)
            Check.RUNNING -> setOf(Check.COMPLETE, Check.FAILED, Check.REVOKED)
            else -> emptySet()
        }
        if (status.status !in permitted) deny()
        check = status.status; checkObserved = status.observed
    }
    fun tick(now: Long) {
        val expiry = receipt?.expires ?: offer?.expires ?: return
        if (now >= expiry && phase !in setOf(Phase.REVOKED, Phase.EXPIRED)) {
            phase = Phase.EXPIRED; view = null; receipt = null; check = Check.EXPIRED
        } else if (check in setOf(Check.WAITING, Check.CONFIRMATION_REQUIRED) && now >= checkExpiry) {
            check = Check.EXPIRED
        }
    }
    fun revoke() { phase = Phase.REVOKED; view = null; receipt = null; check = Check.REVOKED }
    // These are preview labels, never a production success signal.
    val pairLabel: String get() = when (phase) {
        Phase.EMPTY -> "Demo: no offer"
        Phase.PARSED_UNVERIFIED -> "Demo: code parsed; not verified"
        Phase.WAITING_OWNER -> "Demo: waiting for owner confirmation"
        Phase.CONFIRMED_NO_DATA -> "Demo: pairing confirmation; no data received"
        Phase.FIXTURE_PAGE -> "Demo: fixture page staged; no synchronization performed"
        Phase.EXPIRED -> "Demo: authorization expired"
        Phase.REVOKED -> "Demo: authorization revoked"
    }
    val checkLabel: String get() = when (check) {
        Check.NONE -> "Demo: no PC check request"
        Check.WAITING -> "Demo: request pending; PC has not acknowledged"
        Check.CONFIRMATION_REQUIRED -> "Demo: PC confirmation required"
        Check.RUNNING -> "Demo: PC acknowledged running"
        Check.COMPLETE -> "Demo: PC completion acknowledged; no actual check performed"
        Check.DECLINED -> "Demo: declined"
        Check.EXPIRED -> "Demo: request expired"
        Check.REVOKED -> "Demo: revoked"
        Check.RATE_LIMITED -> "Demo: rate limited"
        Check.FAILED -> "Demo: failed"
    }
}

class CommercialEnrollmentPresentationContractTest {
    private val now = 1893456000L
    private val account = "1".repeat(64)
    private val link = "https://kad.arbitr.ru/Card/11111111-2222-4333-8444-555555555555"
    private val id = "11111111-2222-4333-8444-555555555555"
    private fun code(): String {
        val fixture = javaClass.getResourceAsStream("/commercial_endpoint_pairing_v1.txt")!!
            .bufferedReader(Charsets.US_ASCII).useLines { lines -> lines.first { it.startsWith("offer=") }.substringAfter('=') }
        val raw = fixture.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
        return "cm-e2e1:" + Base64.getUrlEncoder().withoutPadding().encodeToString(raw)
    }
    private fun staged(): EnrollmentPreview = EnrollmentPreview().apply {
        parseDemoCode(code(), now); waitForOwner(now)
        val current = offer!!
        acceptSyntheticReceipt(EnrollmentPreview.Receipt(current.digest,current.pair,current.generation,account,true,true,true,now,now+600),now)
    }
    private fun gate() = SharedLinkPageReceiver.Admission(account,1,"2".repeat(64),"3".repeat(64),"4".repeat(64),now-1,now+600,true)
    private fun reply(admission: SharedLinkPageReceiver.Admission, complete: Boolean): SharedLinkPageReceiver.VerifiedReply {
        val digest = "a".repeat(64)
        val page = JsonObject(mapOf("snapshot" to JsonPrimitive("9".repeat(32)),"revision" to JsonPrimitive(1),
            "total" to JsonPrimitive(1),"offset" to JsonPrimitive(0),"links" to JsonArray(listOf(JsonPrimitive(link))),
            "complete" to JsonPrimitive(complete),"next" to JsonNull))
        val body = PersistentJson.bytes(JsonObject(mapOf("reply_to" to JsonPrimitive(digest),"result" to page)))
        return SharedLinkPageReceiver.VerifiedReply(admission,null,digest,body)
    }
    @Test fun parseAndConsentNeverDeclareRealSync() {
        val model=EnrollmentPreview();model.parseDemoCode(code(),now)
        assertEquals(EnrollmentPreview.Phase.PARSED_UNVERIFIED,model.phase)
        assertEquals(0,model.stagedCount);assertTrue(model.pairLabel.contains("not verified"))
        model.waitForOwner(now);val o=model.offer!!
        assertThrows(IllegalArgumentException::class.java){model.acceptSyntheticReceipt(EnrollmentPreview.Receipt(o.digest,o.pair,o.generation,account,true,false,true,now,now+600),now)}
        assertEquals(EnrollmentPreview.Phase.WAITING_OWNER,model.phase)
        assertEquals(EnrollmentPreview.Phase.CONFIRMED_NO_DATA,staged().phase)
        assertThrows(IllegalArgumentException::class.java){EnrollmentPreview().parseDemoCode(code(),now+300)}
    }
    @Test fun completeFixturePageOnlyAfterIndependentAdmission() {
        val model=staged();val admission=gate()
        assertThrows(IllegalArgumentException::class.java){model.stageSyntheticReceiver(admission,{admission},{now}){reply(admission,false)}}
        assertEquals(0,model.stagedCount)
        model.stageSyntheticReceiver(admission,{admission},{now}){reply(admission,true)}
        assertEquals(1,model.stagedCount);assertTrue(model.pairLabel.contains("no synchronization"))
        assertThrows(IllegalArgumentException::class.java){model.stageSyntheticReceiver(admission,{null},{now}){reply(admission,true)}}
        assertEquals(0,model.stagedCount);assertEquals(EnrollmentPreview.Phase.CONFIRMED_NO_DATA,model.phase)
        model.revoke();assertEquals(0,model.stagedCount);assertEquals(EnrollmentPreview.Phase.REVOKED,model.phase)
    }
    @Test fun requestPendingUntilExactAcknowledgementAndNoArbitraryAction() {
        val model=staged();model.requestSyntheticPcCheck(id,now,now+300)
        assertTrue(model.checkLabel.contains("pending"));val generation=model.offer!!.generation
        fun status(s:EnrollmentPreview.Check,t:Long,command:String=id)=EnrollmentPreview.CheckStatus(command,account,generation,s,t)
        assertThrows(IllegalArgumentException::class.java){model.acceptSyntheticPcStatus(status(EnrollmentPreview.Check.COMPLETE,now+1),now+1)}
        assertThrows(IllegalArgumentException::class.java){model.acceptSyntheticPcStatus(status(EnrollmentPreview.Check.CONFIRMATION_REQUIRED,now+1,"other"),now+1)}
        model.acceptSyntheticPcStatus(status(EnrollmentPreview.Check.CONFIRMATION_REQUIRED,now+1),now+1)
        model.acceptSyntheticPcStatus(status(EnrollmentPreview.Check.RUNNING,now+2),now+2)
        model.acceptSyntheticPcStatus(status(EnrollmentPreview.Check.COMPLETE,now+3),now+3)
        assertTrue(model.checkLabel.contains("no actual check"));model.tick(now+600)
        assertEquals(EnrollmentPreview.Phase.EXPIRED,model.phase);assertEquals(0,model.stagedCount)
    }
}
