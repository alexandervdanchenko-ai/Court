package ru.danchenko.courtmonitor.core

import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import org.junit.Assert.*
import org.junit.Test

class CommercialMobileAdmissionTest {
    private val secret=Ed25519PrivateKeyParameters(SecureRandom())
    private val spki=Base64.getEncoder().encodeToString(byteArrayOf(
        0x30,0x2a,0x30,0x05,0x06,0x03,0x2b,0x65,0x70,0x03,0x21,0x00)+secret.generatePublicKey().encoded)
    private fun b64(value:ByteArray)=Base64.getUrlEncoder().withoutPadding().encodeToString(value)
    private fun random()=ByteArray(32).also{SecureRandom().nextBytes(it)}
    private val token="ps1_"+b64(random())
    private val aes=b64(random())
    private val device="0123456789abcdef0123456789abcdef"
    private val node="p-test-node"
    private val issuer="https://issuer.example.invalid"
    private val code="courtmon://pair-personal?v=3&r=$issuer&n=$node&d=$device&t=$token&k=$aes"
    private val lanCode="courtmon://pair-personal?v=4&r=https://192.168.1.5:45678&n=$node&d=$device&t=pq1_"+
        b64(random())+"&k=$aes&fp="+"1".repeat(64)
    private val now=1_800_000_000L
    private val gate=CommercialMobileAdmission(issuer,spki,"sandbox")
    private val pair get()=gate.parsePair(code)
    private fun hash(value:String)=MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.US_ASCII))
        .joinToString(""){ "%02x".format(it.toInt() and 255) }
    private fun payload(monitor:Boolean=false)=buildJsonObject {
        put("format",CommercialMobileAdmission.FORMAT);put("audience",CommercialMobileAdmission.AUDIENCE)
        put("environment","sandbox");put("issuer",issuer);put("account_binding","a".repeat(64));put("generation","b".repeat(64))
        put("device_id",device);put("node_id",node);put("reader_hash",hash(token));put("scope","mobile_read")
        put("status","active");put("issued_at",now-1);put("access_until",now+60);put("subscription_until",now+300)
        put("monitor_public",monitor)
    }
    private fun sign(bytes:ByteArray):String {
        val signer=Ed25519Signer();signer.init(true,secret)
        val domain="courtmon-commercial-mobile/1|".toByteArray(Charsets.US_ASCII)
        signer.update(domain,0,domain.size);signer.update(bytes,0,bytes.size)
        return b64(bytes)+"."+b64(signer.generateSignature())
    }
    private fun grant(p:JsonObject=payload())=sign(PersistentJson.bytes(p))
    private fun changed(p:JsonObject,k:String,v:JsonPrimitive)=JsonObject(p.toMutableMap().apply{put(k,v)})
    private fun denied(action:()->Unit) {
        try{action();fail("expected rejection")}catch(_:PersonalReadException){}
    }
    @Test fun ownPcLanRemainsPersonalOnlyAndLegacyDevKeyDenied() {
        assertTrue(PersonalReaderPair.parse(lanCode,"").isLan)
        denied{gate.parsePair(lanCode)}
        denied{gate.requirePermit(PersonalReaderPair.parse(lanCode,""),grant(),now,CommercialMobileAdmission.Operation.READ_SNAPSHOT)}
        denied{gate.parsePair(code.replace(issuer,"https://other.example.invalid"))}
        denied{CommercialMobileAdmission(issuer,"MCowBQYDK2VwAyEAuwKJ5BU1a9hnita4P+IgOKi4bltdK/MSVPZ9c+m53/0=","live")}
        denied{CommercialMobileAdmission("https://127.0.0.1:18443",spki,"live")}
    }
    @Test fun authenticatedGrantAndDefaultMonitorOff() {
        val p=pair
        val current=gate.requirePermit(p,grant(),now,CommercialMobileAdmission.Operation.READ_SNAPSHOT)
        assertEquals(now+60,current.accessUntil)
        assertEquals("a".repeat(64),current.accountBinding)
        denied{gate.requirePermit(p,grant(),now,CommercialMobileAdmission.Operation.MONITOR_PUBLIC,true)}
        denied{gate.requirePermit(p,grant(payload(true)),now,CommercialMobileAdmission.Operation.MONITOR_PUBLIC,false)}
        gate.requirePermit(p,grant(payload(true)),now,CommercialMobileAdmission.Operation.MONITOR_PUBLIC,true)
        denied{gate.requirePermit(p,grant(),now,CommercialMobileAdmission.Operation.SEND)}
        denied{gate.requirePermit(p,grant(),now,CommercialMobileAdmission.Operation.PAYMENT)}
    }
    @Test fun rejectWrongBindingIssuerEnvironmentScopeTimesAndUnsigned() {
        val p=pair
        val cases=listOf(
            "device_id" to JsonPrimitive("z".repeat(32)),
            "node_id" to JsonPrimitive("wrong-node"),
            "reader_hash" to JsonPrimitive("c".repeat(64)),
            "issuer" to JsonPrimitive("https://other.example.invalid"),
            "environment" to JsonPrimitive("live"),
            "scope" to JsonPrimitive("desktop_publish"),
            "audience" to JsonPrimitive("courtmon-personal"),
            "status" to JsonPrimitive("blocked"),
            "issued_at" to JsonPrimitive(now+1),
            "access_until" to JsonPrimitive(now-1),
            "access_until" to JsonPrimitive(now+301),
            "subscription_until" to JsonPrimitive(now+30),
        )
        for((k,v) in cases)denied{
            gate.requirePermit(p,grant(changed(payload(),k,v)),now,CommercialMobileAdmission.Operation.VIEW_SNAPSHOT)
        }
        denied{gate.requirePermit(p,grant(),now+60,CommercialMobileAdmission.Operation.VIEW_SNAPSHOT)}
        denied{gate.requirePermit(p,"{}",now,CommercialMobileAdmission.Operation.VIEW_SNAPSHOT)}
        val parts=grant().split('.')
        denied{gate.requirePermit(p,parts[0]+"."+b64(ByteArray(64)),now,CommercialMobileAdmission.Operation.VIEW_SNAPSHOT)}
        denied{gate.requirePermit(p,sign((" "+payload().toString()).toByteArray(Charsets.UTF_8)),now,CommercialMobileAdmission.Operation.VIEW_SNAPSHOT)}
        val duplicate=PersistentJson.bytes(payload()).toString(Charsets.UTF_8).replaceFirst("{","{\"status\":\"active\",")
        denied{gate.requirePermit(p,sign(duplicate.toByteArray(Charsets.UTF_8)),now,CommercialMobileAdmission.Operation.VIEW_SNAPSHOT)}
    }
    @Test fun rejectPriorGenerationAccountRollbackAndReaderReplacement() {
        val p=pair
        val previous=gate.requirePermit(p,grant(),now,CommercialMobileAdmission.Operation.READ_SNAPSHOT)
        for((key,value) in listOf(
            "generation" to JsonPrimitive("c".repeat(64)),
            "account_binding" to JsonPrimitive("c".repeat(64)),
            "issued_at" to JsonPrimitive(now-2),
        ))denied{gate.requirePermit(p,grant(changed(payload(),key,value)),now,CommercialMobileAdmission.Operation.READ_SNAPSHOT,previous=previous)}
        val secondToken="ps1_"+b64(random())
        val second=gate.parsePair(code.replace(token,secondToken))
        denied{gate.requirePermit(second,grant(changed(payload(),"reader_hash",JsonPrimitive(hash(secondToken)))),
            now,CommercialMobileAdmission.Operation.READ_SNAPSHOT,previous=previous)}
    }
}
