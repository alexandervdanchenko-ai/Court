package ru.danchenko.courtmonitor.core

import java.util.Base64
import org.junit.Assert.*
import org.junit.Test

/** Python Ed25519 public fixtures generated offline; no private key retained. */
class CommercialCabinetWireTest {
    private val now = 1800000000L
    private val pin = Base64.getDecoder().decode("9mcnomtPnaoYKEu7OUkD5ArWeQHjAZj6SZxVQz4ue9E=")
    private val nonce = "YWFhYWFhYWFhYWFhYWFhYQ"
    private val context = CommercialCabinetContext("fixture@example.invalid","fixture_phone_0001",
        "a".repeat(64),"fixture","8dabacc639f715dcaf3fb525df75227230016c533e8c143e1059312107fbeba6",
        "b".repeat(64),now-1,now+900)
    private val trial = """{"payload":{"access_until":1800000900,"audience":"courtmonitor-commercial-mobile-cabinet","checked_at":1800000000,"device_id":"fixture_phone_0001","display_until":1800000060,"email":"fixture@example.invalid","grant_tag":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","key_id":"fixture","kind":"trial","nonce":"YWFhYWFhYWFhYWFhYWFhYQ","v":1},"sig":"MC++GRiZ+SpSVzVduEtCqyL/YJCNn+Tch1y9O5aLDKIKdgTNyQs8+6fOF6GAJ3e/oGo/ZE1pn3v7+miJGQeHBw=="}"""
    private val paid = """{"payload":{"access_until":1800000900,"audience":"courtmonitor-commercial-mobile-cabinet","checked_at":1800000000,"device_id":"fixture_phone_0001","display_until":1800000060,"email":"fixture@example.invalid","grant_tag":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","key_id":"fixture","kind":"paid","nonce":"YWFhYWFhYWFhYWFhYWFhYQ","v":1},"sig":"1HcFDcQ5tiAYjeolXysD/Gv9t+wW2qZllzp/9ghV4aV/e7ASAQMZ0NsEqKWAsQnd1ywb098rjwchefvBenLWBA=="}"""
    private val owner = """{"payload":{"access_until":1800000900,"audience":"courtmonitor-commercial-mobile-cabinet","checked_at":1800000000,"device_id":"fixture_phone_0001","display_until":1800000060,"email":"fixture@example.invalid","grant_tag":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","key_id":"fixture","kind":"complimentary","nonce":"YWFhYWFhYWFhYWFhYWFhYQ","v":1},"sig":"3zHlQm6Jqm888SGGmVKOupo5WCb09s9vGCrly5+/OUcmdal9bATZIX9e8INJIfzOpqykyXChUQO70ZZ+9GXNDw=="}"""

    @Test fun exactCrossLanguageSignatures() {
        for ((wire,kind) in listOf(trial to "trial",paid to "active",owner to "complimentary")) {
            assertEquals(kind,CommercialCabinetWire.verify(wire.toByteArray(),context,nonce,now,pin).state)
        }
    }

    @Test fun wrongIdentityPinAndMalformedWireRejected() {
        for (wire in listOf(trial.replace("fixture@example.invalid","other@example.invalid"),
                trial.replace("courtmonitor-commercial-mobile-cabinet","courtmonitor-commercial-mobile"),
                trial.replace("\"v\":1","\"v\":1,\"v\":1"),trial.replace("1800000060","1800000061"))) {
            assertThrows(Exception::class.java) {
                CommercialCabinetWire.verify(wire.toByteArray(),context,nonce,now,pin)
            }
        }
        assertThrows(Exception::class.java) {
            CommercialCabinetWire.verify(trial.toByteArray(),context,nonce,now+60,pin)
        }
        assertThrows(Exception::class.java) {
            CommercialCabinetWire.verify(trial.toByteArray(),context,nonce,now,ByteArray(32))
        }
    }

    @Test fun foregroundOneUseIdentityAndExpiry() {
        var time=now; var current: CommercialCabinetContext?=context
        val controller=CommercialCabinetController(context,{current},{time},true,"https://courtmonitor.ru",
            pin,IndependentPhoneStatusNonceFence())
        val request=controller.begin(nonce,true)
        assertTrue(controller.accept(request,owner.toByteArray(),true))
        assertEquals(CommercialBuyerCabinetPresentation.State.COMPLIMENTARY,controller.display(true).state)
        assertFalse(controller.accept(request,owner.toByteArray(),true))
        time=now+60
        assertNull(controller.display(true).email)
        assertThrows(Exception::class.java) { controller.begin(nonce,true) }
        current=null
        assertEquals(CommercialBuyerCabinetPresentation.State.REVOKED,controller.display(true).state)
    }
}
