package ru.danchenko.courtmonitor.core

import java.nio.file.Files
import java.nio.file.Paths
import java.security.MessageDigest
import java.util.Base64
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.*
import org.junit.Test

/** Portable fixture-only proof. No native device, real key, bearer or transport. */
class IndependentPhoneStatusDisplayTest {
    private fun fixture(): JsonObject {
        val path = System.getProperty("courtmon.phoneStatusFixture")?.let { Paths.get(it) }
            ?: Paths.get(requireNotNull(System.getProperty("courtmon.sharedFixtures")))
                .parent.resolve("phone_status_display_fixture.json")
        return PersistentJson.json.parseToJsonElement(Files.readString(path)).jsonObject
    }

    private val f by lazy { fixture() }
    private val envelope by lazy { f["envelope"]!!.jsonObject }
    private val payload by lazy { envelope["payload"]!!.jsonObject }
    private val now by lazy { payload["checked_at"]!!.jsonPrimitive.content.toLong() }
    private fun nonce(char: Char) = Base64.getUrlEncoder().withoutPadding()
        .encodeToString(ByteArray(16) { char.code.toByte() })

    // Exact deterministic callback of server-side test_mobile_status.py.
    // Not Ed25519 or a real signing key. Never called by application code.
    private fun sign(bytes: ByteArray): ByteArray = MessageDigest.getInstance("SHA-512")
        .digest("synthetic-dummy-signature/".toByteArray() + bytes)
    private fun verify(bytes: ByteArray, sig: ByteArray) = MessageDigest.isEqual(sign(bytes), sig)
    private fun wire(vararg changes: Pair<String, JsonPrimitive>): ByteArray {
        val p = JsonObject(payload.toMutableMap().apply { putAll(changes) })
        return PersistentJson.bytes(JsonObject(mapOf("payload" to p,
            "sig" to JsonPrimitive(Base64.getEncoder().encodeToString(sign(PersistentJson.bytes(p)))))))
    }

    private fun context(expiry: Long = now+100, role: Int=1, consent: Boolean=true) =
        IndependentPhoneStatusContext(
            SharedLinkPageReceiver.Admission("a".repeat(64),role,"b".repeat(64),"c".repeat(64),
                "d".repeat(64),now-1,expiry,consent),
            payload["device_id"]!!.jsonPrimitive.content,
            payload["grant_tag"]!!.jsonPrimitive.content,
            payload["key_id"]!!.jsonPrimitive.content)

    private fun controller(ctx: IndependentPhoneStatusContext = context(),
        current: () -> IndependentPhoneStatusContext? = { ctx },
        clock: () -> Long = { now },
        verifier: (ByteArray,ByteArray)->Boolean = ::verify,
        fence: IndependentPhoneStatusNonceFence = IndependentPhoneStatusNonceFence(),
    ) = IndependentPhoneStatusController(ctx,current,clock,verifier,fence)

    @Test fun exactExistingFixtureAndConfirmedDisplayOnly() {
        assertArrayEquals(f["canonical_payload_utf8"]!!.jsonPrimitive.content.toByteArray(),
            PersistentJson.bytes(payload))
        assertArrayEquals(f["canonical_envelope_utf8"]!!.jsonPrimitive.content.toByteArray(),
            PersistentJson.bytes(envelope))
        val session = controller()
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        val r = session.begin(nonce('a'),true)
        assertTrue(session.accept(r,wire(),true))
        val shown=session.display(true)
        assertEquals(IndependentPhoneStatusKind.CONFIRMED,shown.kind)
        assertEquals(now+60,shown.accessUntil)
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,shown.kindAt(now+60))
        assertFalse(session.accept(r,wire(),true))
        assertEquals(IndependentPhoneStatusKind.CONFIRMED,session.display(true).kind)
    }

    @Test fun offlineClearsDisplayAndPending() {
        val session=controller()
        assertTrue(session.accept(session.begin(nonce('a'),true),wire(),true))
        assertEquals(IndependentPhoneStatusKind.UNKNOWN_OFFLINE,session.display(false).kind)
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        val pending=session.begin(nonce('b'),true)
        session.display(false)
        assertFalse(session.accept(pending,wire("nonce" to JsonPrimitive(nonce('b'))),true))
    }

    @Test fun oldCallbackCannotSpendNewerAndNonceCannotRepeat() {
        val session=controller()
        val old=session.begin(nonce('a'),true)
        val fresh=session.begin(nonce('b'),true)
        assertFalse(session.accept(old,wire(),true))
        assertTrue(session.accept(fresh,wire("nonce" to JsonPrimitive(nonce('b'))),true))
        assertFalse(session.accept(old,wire(),true))
        assertThrows(IllegalArgumentException::class.java) { session.begin(nonce('b'),true) }
    }

    @Test fun duplicatesMalformedPrivateFieldsAndUnknownGenerationRejected() {
        val good=wire().toString(Charsets.UTF_8)
        val dup=good.replace("\"v\":1","\"v\":1,\"v\":1")
        val dupEnvelope=good.replace("\"payload\":","\"payload\":{},\"payload\":")
        val raw=listOf(dup.toByteArray(),dupEnvelope.toByteArray(),(good+" garbage").toByteArray(),
            "[]".toByteArray(),ByteArray(4097){'x'.code.toByte()},
            wire("notes" to JsonPrimitive("synthetic-private")),
            wire("generation" to JsonPrimitive("b".repeat(64))),
            wire("checked_at" to JsonPrimitive(true)),
            wire("access_until" to JsonPrimitive(now+61)))
        for (invalid in raw) {
            val session=controller()
            val r=session.begin(nonce('a'),true)
            assertFalse(session.accept(r,invalid,true))
            assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
            assertFalse(session.accept(r,wire(),true))
        }
    }

    @Test fun wrongRecipientNonceSignatureAndVerifierRejected() {
        val invalid=listOf(
            wire("nonce" to JsonPrimitive(nonce('b'))),
            wire("device_id" to JsonPrimitive("synthetic_other_phone")),
            wire("grant_tag" to JsonPrimitive("f".repeat(64))),
            wire("key_id" to JsonPrimitive("other")),
            wire("audience" to JsonPrimitive("legacy")),
            PersistentJson.bytes(JsonObject(envelope.toMutableMap().apply { put("sig",JsonPrimitive("A".repeat(88))) })))
        for (bad in invalid) {
            val session=controller()
            assertFalse(session.accept(session.begin(nonce('a'),true),bad,true))
        }
        val refused=controller(verifier={_,_->false})
        assertFalse(refused.accept(refused.begin(nonce('a'),true),wire(),true))
    }

    @Test fun generationChangedDuringVerifyAndRekeyCannotReuseNonce() {
        val expected=context()
        var current=expected
        val fence=IndependentPhoneStatusNonceFence()
        val old=controller(expected,{ current },verifier={ msg,sig ->
            current=expected.copy(admission=expected.admission.copy(generation="e".repeat(64)))
            verify(msg,sig)
        },fence=fence)
        assertFalse(old.accept(old.begin(nonce('a'),true),wire(),true))
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,old.display(true).kind)
        val next=controller(current,{ current },fence=fence)
        assertThrows(IllegalArgumentException::class.java) { next.begin(nonce('a'),true) }
        assertTrue(next.accept(next.begin(nonce('b'),true),wire("nonce" to JsonPrimitive(nonce('b'))),true))
    }

    @Test fun reentrantNewRequestFencesOldResult() {
        lateinit var session:IndependentPhoneStatusController
        var newer:IndependentPhoneStatusRequest?=null
        session=controller(verifier={msg,sig ->
            if(newer==null) newer=session.begin(nonce('b'),true)
            verify(msg,sig)
        })
        assertFalse(session.accept(session.begin(nonce('a'),true),wire(),true))
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        assertTrue(session.accept(requireNotNull(newer),wire("nonce" to JsonPrimitive(nonce('b'))),true))
    }

    @Test fun localExpiryAndClockRollbackNeverExtendStatus() {
        var clock=now
        val session=controller(context(now+10),clock={clock})
        assertTrue(session.accept(session.begin(nonce('a'),true),wire(),true))
        assertEquals(now+10,session.display(true).accessUntil)
        clock=now+9;assertEquals(IndependentPhoneStatusKind.CONFIRMED,session.display(true).kind)
        clock=now+10;assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        clock=now+1;assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
    }

    @Test fun replacementAfterConfirmationClearsOldDisplayUntilFreshAuthority() {
        val expected=context()
        var current:IndependentPhoneStatusContext?=expected
        val session=controller(expected,{ current })
        val original=session.begin(nonce('a'),true)
        assertTrue(session.accept(original,wire(),true))
        assertEquals(IndependentPhoneStatusKind.CONFIRMED,session.display(true).kind)
        current=expected.copy(admission=expected.admission.copy(generation="e".repeat(64)))
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        assertThrows(IllegalArgumentException::class.java) { session.begin(nonce('b'),true) }
        assertFalse(session.accept(original,wire(),true))
        // Even a later matching context cannot resurrect an already cleared display.
        current=expected
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        assertNull(session.display(true).accessUntil)
    }

    @Test fun pendingStatusExpiresBeforeDeliveryWithoutDisplayingLease() {
        var clock=now
        val expected=context(now+5)
        val session=controller(expected,clock={clock})
        val request=session.begin(nonce('a'),true)
        clock=now+5
        assertFalse(session.accept(request,wire(),true))
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        assertNull(session.display(true).accessUntil)
        assertFalse(session.accept(request,wire(),true))
    }

    @Test fun uncertainRefreshClearsPriorConfirmedDisplayAndRejectsLateCallback() {
        val session=controller()
        assertTrue(session.accept(session.begin(nonce('a'),true),wire(),true))
        assertEquals(IndependentPhoneStatusKind.CONFIRMED,session.display(true).kind)
        val refresh=session.begin(nonce('b'),true)
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        assertFalse(session.accept(refresh,"{}".toByteArray(),true))
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
        assertNull(session.display(true).accessUntil)
        assertFalse(session.accept(refresh,wire("nonce" to JsonPrimitive(nonce('b'))),true))
        assertEquals(IndependentPhoneStatusKind.UNKNOWN,session.display(true).kind)
    }

    @Test fun noPhoneConsentOrExpiredContextCannotBegin() {
        for(ctx in listOf(context(role=0),context(consent=false),context(expiry=now))) {
            assertThrows(IllegalArgumentException::class.java) { controller(ctx).begin(nonce('a'),true) }
        }
    }
}
