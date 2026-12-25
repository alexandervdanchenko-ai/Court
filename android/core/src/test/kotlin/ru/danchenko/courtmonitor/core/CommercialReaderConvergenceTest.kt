package ru.danchenko.courtmonitor.core

import java.io.File
import java.net.URLDecoder
import java.net.URLEncoder
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

/** Convergence guard for the later shared PersonalReader v4/v5 core.
 * The only key material used here comes from the checked-in synthetic v3 fixture.
 * No server, real credentials, payment request or device is involved. */
class CommercialReaderConvergenceTest {
    private val fixture=Json.parseToJsonElement(File(System.getProperty("courtmon.legacyFixtures"),
        "personal_v3.json").readText(Charsets.UTF_8)).jsonObject
    private val code=fixture.getValue("code").jsonPrimitive.content
    private val origin=fixture.getValue("origin").jsonPrimitive.content
    private val now=fixture.getValue("now").jsonPrimitive.content.toLong()
    private val envelope=fixture.getValue("envelope").jsonObject
    private fun reject(action:()->Unit) {
        val err=assertThrows(PersonalReadException::class.java) { action() }
        assertEquals(PersonalReadKind.INVALID_PAIR,err.kind)
    }

    @Test fun validLocalCodesNeverBecomeCommercialGrants() {
        for(prefix in listOf("pq1_","pl1_")) {
            val lan=code.replace("v=3","v=4").replace(Regex("r=[^&]+"),
                "r="+URLEncoder.encode("https://192.168.10.2:5555","UTF-8"))
                .replace("ps1_",prefix)+"&fp="+"a".repeat(64)
            // The newer core actually understands these; a rejection due to
            // malformed input would not prove the commercial authority fence.
            assertTrue(PersonalReaderPair.parse(lan,origin).isLan)
            reject { CommercialReaderGrant.admit(true,origin,lan) }
        }
        reject { CommercialReaderGrant.admit(true,origin,code.replace("ps1_","mp2_")) }
        reject { CommercialReaderGrant.admit(true,origin,code.replace("ps1_","pm2_")) }
        assertFalse(PersonalReaderPair.parse(code,origin).isLan)
    }

    private fun transport(body:JsonObject, assertions:(HttpRequest)->Unit) =
        object:HttpTransport {
            override fun execute(request:HttpRequest,maxResponseBytes:Int):HttpResponse {
                assertions(request)
                return HttpResponse(200,mapOf("Content-Type" to listOf("application/json")),
                    body.toString().toByteArray(Charsets.UTF_8))
            }
        }

    @Test fun currentRemoteReaderKeepsSubscriptionAndAccessSeparateWithoutPcOrMobilePaymentAuthority() {
        val grant=CommercialReaderGrant.admit(true,origin,code)
        var calls=0
        val result=grant.read(null,transport(envelope) { request->
            calls++
            assertEquals("GET",request.method)
            assertEquals("/api/sync/snapshot",request.url.path)
            assertEquals("node_id=p-synthetic-node&after=0",request.url.query)
            assertNull(request.body)
            assertNull(request.headers["X-CourtMon-Snapshot-Schema"])
            assertTrue(request.headers.getValue("Authorization").startsWith("Bearer ps1_"))
        }) { now }
        assertEquals(1,calls)
        assertFalse(result.localOnly)
        assertNull(result.pairingCode)
        val case=result.snapshot!!.cases.single()
        assertNull(case.caseRef);assertNull(case.publicUrl);assertNull(case.uid);assertNull(case.details)
        assertEquals(now+7*86400L,result.access.subscriptionUntil)
        assertEquals(now+5*86400L,result.access.accessUntil)
        assertEquals(now,result.access.checkedAt)
        // The short verified viewing lease expires before either timestamp,
        // never infer renewed payment or a trial state from this read grant.
        assertEquals(CommercialReaderDisplay.HIDDEN,CommercialReaderDisplayPolicy.state(result,now+301))
    }

    private fun changedVersion(version:Int,withExtra:Boolean):JsonObject {
        val pair=PersonalReaderPair.parse(code,origin)
        val original=envelope.getValue("items").jsonArray.single().jsonObject
        val upload=original.getValue("upload_id").jsonPrimitive.content
        val oldBlob=Base64.getDecoder().decode(original.getValue("blob_b64").jsonPrimitive.content)
        val source=Json.parseToJsonElement(String(pair.open(oldBlob,upload),Charsets.UTF_8)).jsonObject
        val case=source.getValue("cases").jsonArray.single().jsonObject
        val row=if(withExtra)JsonObject(case.toMutableMap().apply {
            put("case_ref",JsonPrimitive("a".repeat(64)))
            put("public_url",JsonPrimitive("https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef"))
        }) else case
        val payload=JsonObject(source.toMutableMap().apply {
            put("v",JsonPrimitive(version))
            put("cases",JsonArray(listOf(row)))
        })
        val keyRaw=URLDecoder.decode(code.substringAfter("k=").substringBefore('&'),"UTF-8")
        val key=Base64.getUrlDecoder().decode(keyRaw)
        val nonce=ByteArray(12).also{SecureRandom().nextBytes(it)}
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE,SecretKeySpec(key,"AES"),GCMParameterSpec(128,nonce))
        cipher.updateAAD("courtmon-personal/3|${pair.node}|$upload".toByteArray(Charsets.US_ASCII))
        val sealed=nonce+cipher.doFinal(payload.toString().toByteArray(Charsets.UTF_8))
        val hash=MessageDigest.getInstance("SHA-256").digest(sealed)
            .joinToString(""){"%02x".format(it.toInt() and 255)}
        val item=JsonObject(original.toMutableMap().apply {
            put("blob_b64",JsonPrimitive(Base64.getEncoder().encodeToString(sealed)))
            put("sha256",JsonPrimitive(hash))
        })
        return JsonObject(envelope.toMutableMap().apply { put("items",JsonArray(listOf(item))) })
    }

    @Test fun authenticatedV4V5AndExtraV3FieldsAreRejectedAtCommercialReaderEntryPoint() {
        val grant=CommercialReaderGrant.admit(true,origin,code)
        for(body in listOf(changedVersion(4,false),changedVersion(5,true),changedVersion(3,true))) {
            var calls=0
            val err=assertThrows(PersonalReadException::class.java) {
                grant.read(null,transport(body) { request->
                    calls++
                    assertEquals("GET",request.method)
                    assertEquals("/api/sync/snapshot",request.url.path)
                    assertNull(request.headers["X-CourtMon-Snapshot-Schema"])
                }) { now }
            }
            assertEquals(PersonalReadKind.INVALID_RESPONSE,err.kind)
            assertEquals(1,calls) // no downgrade or LAN fallback
        }
    }
}
