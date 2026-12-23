package ru.danchenko.courtmonitor.core

import java.io.File
import java.nio.charset.StandardCharsets
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.*
import org.junit.Test

class PersonalReaderTest {
    private val fixture=Json.parseToJsonElement(File(System.getProperty("courtmon.legacyFixtures"),
        "personal_v3.json").readText(StandardCharsets.UTF_8)).let{it as JsonObject}
    private fun str(obj:JsonObject,name:String)=(obj[name] as JsonPrimitive).content
    private val code get()=str(fixture,"code")
    private val origin get()=str(fixture,"origin")
    private val now get()=str(fixture,"now").toLong()
    private val envelope get()=fixture["envelope"] as JsonObject
    private fun pair()=PersonalReaderPair.parse(code,origin)
    private fun raw(e:JsonObject=envelope)=e.toString().toByteArray(Charsets.UTF_8)
    private fun denied(kind:PersonalReadKind,action:()->Unit) {
        try { action();fail("expected rejection") }
        catch(e:PersonalReadException) { assertEquals(kind,e.kind) }
    }
    private fun changeItem(key:String,value:JsonPrimitive):JsonObject {
        val original=(envelope["items"] as JsonArray)[0] as JsonObject
        return JsonObject(envelope.toMutableMap().apply {
            put("items",JsonArray(listOf(JsonObject(original.toMutableMap().apply{put(key,value)}))))
        })
    }

    @Test fun pythonFixtureAndGetRequest() {
        val p=pair()
        val r=PersonalReaderProtocol.request(p)
        assertEquals("GET",r.method)
        assertEquals("/api/sync/snapshot",r.url.path)
        assertEquals("node_id=p-synthetic-node&after=0",r.url.query)
        assertNull(r.body)
        assertFalse(r.url.toString().contains("ps1_"))
        assertFalse(p.toString().contains(code))
        val ok=PersonalReaderProtocol.decode(raw(),p,null,now)
        assertEquals("SYN_CASE",ok.snapshot!!.cases[0].number)
        assertEquals(9L,ok.cursor!!.sequence)
        assertEquals(now+5*86400,ok.access.accessUntil)
        assertEquals(ok.cursor,PersonalReaderProtocol.decode(raw(),p,ok.cursor,now).cursor)
    }
    @Test fun strictPairAndOrigin() {
        denied(PersonalReadKind.INVALID_PAIR){PersonalReaderPair.parse(code,"https://other.invalid")}
        denied(PersonalReadKind.INVALID_PAIR){PersonalReaderPair.parse(code+"&t=foo",origin)}
        denied(PersonalReadKind.INVALID_PAIR){PersonalReaderPair.parse(code+"&a=legacy",origin)}
        denied(PersonalReadKind.INVALID_PAIR){PersonalReaderPair.parse(code.replace("pair-personal","pair"),origin)}
    }
    @Test fun replayWrongNodeAndTampering() {
        val p=pair()
        val ok=PersonalReaderProtocol.decode(raw(),p,null,now)
        denied(PersonalReadKind.ROLLBACK){PersonalReaderProtocol.decode(raw(changeItem("server_seq",JsonPrimitive(8))),p,ok.cursor,now)}
        denied(PersonalReadKind.ROLLBACK){PersonalReaderProtocol.decode(raw(changeItem("server_seq",JsonPrimitive(10))),p,ok.cursor,now)}
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(raw(changeItem("node_id",JsonPrimitive("foreign"))),p,null,now)}
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(raw(changeItem("sha256",JsonPrimitive("0".repeat(64)))),p,null,now)}
    }
    @Test fun deniedTransportAndBoundedResponse() {
        val p=pair()
        val transport=object:HttpTransport {
            override fun execute(request:HttpRequest,maxResponseBytes:Int):HttpResponse {
                assertEquals(PersonalReaderProtocol.MAX_RESPONSE_BYTES,maxResponseBytes)
                assertEquals("GET",request.method)
                return HttpResponse(403)
            }
        }
        denied(PersonalReadKind.ACCESS_DENIED){PersonalReaderProtocol.fetch(p,null,transport,now)}
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(ByteArray(PersonalReaderProtocol.MAX_RESPONSE_BYTES+1),p,null,now)}
    }
    @Test fun staleAccessOrMissingSnapshotRejected() {
        val p=pair()
        val ok=PersonalReaderProtocol.decode(raw(),p,null,now)
        val empty=JsonObject(envelope.toMutableMap().apply{put("items",JsonArray(emptyList()))})
        assertNull(PersonalReaderProtocol.decode(raw(empty),p,null,now).snapshot)
        denied(PersonalReadKind.ROLLBACK){PersonalReaderProtocol.decode(raw(empty),p,ok.cursor,now)}
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(raw(),p,null,now+1000)}
    }
    @Test fun reenterSameSnapshotLineageDoesNotResetCursor() {
        val p=pair()
        val decoded=PersonalReaderProtocol.decode(raw(),p,null,now)
        val old=PersonalReaderRecord(code,decoded.cursor)
        val reordered=code.substringBefore('?')+"?"+code.substringAfter('?').split('&').reversed().joinToString("&")
        val same=PersonalReaderPair.parse(reordered,origin)
        assertEquals(decoded.cursor,PersonalReaderProtocol.replacementCursor(same,old,origin))
        // Reissued token with the same node+key is still the same ciphertext lineage.
        val rotatedToken=code.replace(Regex("ps1_[A-Za-z0-9_-]{43}"),"ps1_"+"Z".repeat(43))
        assertEquals(decoded.cursor,PersonalReaderProtocol.replacementCursor(PersonalReaderPair.parse(rotatedToken,origin),old,origin))
        val other=PersonalReaderPair.parse(code.replace("p-synthetic-node","p-other-fixture"),origin)
        assertNull(PersonalReaderProtocol.replacementCursor(other,old,origin))
        denied(PersonalReadKind.INVALID_PAIR){PersonalReaderProtocol.replacementCursor(p,PersonalReaderRecord("bad",decoded.cursor),origin)}
        denied(PersonalReadKind.ROLLBACK){
            PersonalReaderProtocol.decode(raw(changeItem("server_seq",JsonPrimitive(8))),same,
                PersonalReaderProtocol.replacementCursor(same,old,origin),now)
        }
    }

    @Test fun accessChecksCompletionClockNotRequestStart() {
        val expiredAccess=JsonObject((envelope["access"] as JsonObject).toMutableMap().apply {
            put("access_until",JsonPrimitive(now+1))
        })
        val e=JsonObject(envelope.toMutableMap().apply{put("access",expiredAccess)})
        val transport=object:HttpTransport{
            override fun execute(request:HttpRequest,maxResponseBytes:Int)=
                HttpResponse(200,mapOf("Content-Type" to listOf("application/json")),raw(e))
        }
        denied(PersonalReadKind.ACCESS_DENIED){
            PersonalReaderProtocol.fetch(pair(),null,transport,completionClock={now+2})
        }
    }

    @Test fun foregroundDisplayDistinguishesStaleSnapshotFromExpiredAccess() {
        val a=PersonalReaderAccess(now,now+600,now+60)
        val stale=PersonalReaderSnapshot(now-3601,listOf(PersonalReaderCase("SYN_CASE","SYN_COURT","","")))
        assertTrue(PersonalReaderDisplayPolicy.accessCurrent(a,now))
        assertTrue(PersonalReaderDisplayPolicy.snapshotStale(stale,now))
        assertFalse(PersonalReaderDisplayPolicy.snapshotStale(stale.copy(generated=now-3600),now))
        assertFalse(PersonalReaderDisplayPolicy.accessCurrent(a,now+60))
        assertFalse(PersonalReaderDisplayPolicy.accessCurrent(a,now-301))
        assertFalse(PersonalReaderDisplayPolicy.accessCurrent(a.copy(accessUntil=now+1000),now+301))
        assertFalse(stale.toString().contains("SYN_CASE"))
        assertFalse(stale.cases.first().toString().contains("SYN_COURT"))
    }

    @Test fun encryptedRecordRoundtripAndDelete() {
        val p=pair();val decoded=PersonalReaderProtocol.decode(raw(),p,null,now)
        val key=SyncKey(ByteArray(32){it.toByte()})
        val cipher=object:PairingCipher {
            override fun seal(plaintext:ByteArray)=key.seal(plaintext)
            override fun open(blob:ByteArray)=key.open(blob)
        }
        var disk:ByteArray?=null
        val storage=object:PersonalReaderStorage {
            override fun read()=disk?.copyOf()
            override fun write(blob:ByteArray){disk=blob.copyOf()}
            override fun delete(){disk=null}
        }
        val s=EncryptedPersonalReaderStore(storage,cipher)
        s.save(PersonalReaderRecord(code,decoded.cursor))
        assertFalse(String(disk!!,Charsets.UTF_8).contains(code))
        assertEquals(decoded.cursor,s.load()!!.cursor)
        assertEquals(code,s.load()!!.code)
        denied(PersonalReadKind.INVALID_PAIR){s.save(PersonalReaderRecord(code,decoded.cursor!!.copy(sequence=0)))}
        assertEquals(decoded.cursor,s.load()!!.cursor)
        denied(PersonalReadKind.INVALID_PAIR){s.save(PersonalReaderRecord("",null))}
        assertEquals(code,s.load()!!.code)
        s.disconnect();assertNull(s.load())
    }

    private fun lanCode(host:String="192.168.10.2",port:Int=8799):String =
        code.replace("v=3","v=4").replace(Regex("r=[^&]+"),
            "r="+java.net.URLEncoder.encode("https://$host:$port","UTF-8"))
            .replace("ps1_","pq1_")+"&fp="+"a".repeat(64)

    @Test fun personalLanRequiresPrivateNumericOriginAndPin() {
        val p=PersonalReaderPair.parse(lanCode(),"")
        assertTrue(p.isLan)
        assertEquals("192.168.10.2",p.origin.host)
        assertEquals(8799,p.origin.port)
        for(host in listOf("127.0.0.1","8.8.8.8","172.32.0.1","router.local","192.168.01.1"))
            denied(PersonalReadKind.INVALID_PAIR){PersonalReaderPair.parse(lanCode(host),"")}
        denied(PersonalReadKind.INVALID_PAIR){PersonalReaderPair.parse(lanCode().substringBefore("&fp="),"")}
        denied(PersonalReadKind.INVALID_PAIR){PersonalReaderPair.parse(lanCode()+"&fp="+"b".repeat(64),"")}
    }

    @Test fun oneTimeLanClaimThenReadAndStoreRotatedToken() {
        val p=PersonalReaderPair.parse(lanCode(),"")
        val claim="pl1_"+"A".repeat(43)
        val shortAccess=JsonObject((envelope["access"] as JsonObject).toMutableMap().apply {
            put("access_until",JsonPrimitive(now+60))
        })
        val shortEnvelope=JsonObject(envelope.toMutableMap().apply{put("access",shortAccess)})
        var calls=0
        val transport=object:HttpTransport {
            override fun execute(r:HttpRequest,maxResponseBytes:Int):HttpResponse {
                calls++
                assertEquals("192.168.10.2",r.url.host)
                val response=if(calls==1){
                    assertEquals("POST",r.method);assertEquals("/api/personal/pair",r.url.path)
                    assertTrue(r.headers["Authorization"]!!.startsWith("Bearer pq1_"))
                    assertEquals(1024,maxResponseBytes)
                    ("{\"token\":\"$claim\"}").toByteArray()
                }else{
                    assertEquals("GET",r.method);assertEquals("/api/personal/snapshot",r.url.path)
                    assertEquals("Bearer $claim",r.headers["Authorization"])
                    raw(shortEnvelope)
                }
                return HttpResponse(200,mapOf("Content-Type" to listOf("application/json")),response)
            }
        }
        val result=PersonalReaderProtocol.fetch(p,null,transport,now)
        assertTrue(result.localOnly)
        assertEquals("SYN_CASE",result.snapshot!!.cases[0].number)
        val persisted=result.pairingCode!!
        assertFalse(persisted.contains("pq1_"))
        assertFalse(result.toString().contains(claim))
        val reader=PersonalReaderPair.parse(persisted,"")
        val refreshed=PersonalReaderProtocol.fetch(reader,result.cursor,transport,now)
        assertNull(refreshed.pairingCode)
        assertEquals(3,calls)
        denied(PersonalReadKind.INVALID_RESPONSE){
            PersonalReaderProtocol.decode(raw(),reader,null,now)
        }
    }

    @Test fun personalLanTransportDiagnosticsClassifyTypesWithoutExceptionText() {
        val secret="SYNTHETIC_SECRET_DO_NOT_DISPLAY"
        assertEquals(PersonalLanTransportFailure.TIMEOUT,
            classifyPersonalLanFailure(java.net.SocketTimeoutException(secret)))
        assertEquals(PersonalLanTransportFailure.TLS,
            classifyPersonalLanFailure(javax.net.ssl.SSLHandshakeException(secret)))
        assertEquals(PersonalLanTransportFailure.CONNECTIVITY,
            classifyPersonalLanFailure(java.net.ConnectException(secret)))
        for((failure,diagnostic) in listOf(
            PersonalLanTransportFailure.TIMEOUT to PersonalReadDiagnostic.LAN_PAIR_TIMEOUT,
            PersonalLanTransportFailure.TLS to PersonalReadDiagnostic.LAN_PAIR_TLS,
            PersonalLanTransportFailure.CONNECTIVITY to PersonalReadDiagnostic.LAN_PAIR_NETWORK
        )){
            val transport=object:HttpTransport {
                override fun execute(r:HttpRequest,maxResponseBytes:Int):HttpResponse {
                    assertEquals("POST",r.method)
                    throw ChannelException(ChannelErrorKind.NETWORK,personalLanFailure=failure)
                }
            }
            try {
                PersonalReaderProtocol.fetch(PersonalReaderPair.parse(lanCode(),""),null,transport,now)
                fail("expected rejection")
            }catch(e:PersonalReadException) {
                assertEquals(PersonalReadKind.UNAVAILABLE,e.kind)
                assertEquals(diagnostic,e.diagnostic)
                assertFalse(e.message.orEmpty().contains(secret))
                assertFalse(e.message.orEmpty().contains("192.168.10.2"))
                assertFalse(e.message.orEmpty().contains("pq1_"))
                assertNull(e.cause)
            }
        }
    }

    @Test fun personalLanPairAndSnapshotFailuresAreDistinct() {
        val p=PersonalReaderPair.parse(lanCode(),"")
        val claim="pl1_"+"A".repeat(43)
        fun check(kind:PersonalReadKind,diagnostic:PersonalReadDiagnostic,first:HttpResponse,
                  second:HttpResponse?=null,secondFailure:PersonalLanTransportFailure?=null) {
            var calls=0
            val transport=object:HttpTransport{
                override fun execute(r:HttpRequest,maxResponseBytes:Int):HttpResponse {
                    calls++
                    if(calls==1){
                        assertEquals("POST",r.method);return first
                    }
                    assertEquals("GET",r.method)
                    if(secondFailure!=null)throw ChannelException(ChannelErrorKind.NETWORK,personalLanFailure=secondFailure)
                    return second ?: error("unexpected GET")
                }
            }
            try {
                PersonalReaderProtocol.fetch(p,null,transport,now);fail("expected rejection")
            }catch(e:PersonalReadException) {
                assertEquals(kind,e.kind);assertEquals(diagnostic,e.diagnostic)
                assertFalse(e.message.orEmpty().contains(claim))
            }
            assertEquals(if(second!=null || secondFailure!=null)2 else 1,calls)
        }
        check(PersonalReadKind.ACCESS_DENIED,PersonalReadDiagnostic.LAN_PAIR_REJECTED,HttpResponse(403))
        check(PersonalReadKind.INVALID_RESPONSE,PersonalReadDiagnostic.LAN_PAIR_RESPONSE,
            HttpResponse(200,mapOf("Content-Type" to listOf("application/json")),"{}".toByteArray()))
        val accepted=HttpResponse(200,mapOf("Content-Type" to listOf("application/json")),
            JsonObject(mapOf("token" to JsonPrimitive(claim))).toString().toByteArray())
        check(PersonalReadKind.ACCESS_DENIED,PersonalReadDiagnostic.LAN_SNAPSHOT_REJECTED,accepted,HttpResponse(403))
        check(PersonalReadKind.UNAVAILABLE,PersonalReadDiagnostic.LAN_SNAPSHOT_RESPONSE,accepted,HttpResponse(503))
        check(PersonalReadKind.UNAVAILABLE,PersonalReadDiagnostic.LAN_SNAPSHOT_TIMEOUT,accepted,
            secondFailure=PersonalLanTransportFailure.TIMEOUT)
        check(PersonalReadKind.INVALID_RESPONSE,PersonalReadDiagnostic.LAN_SNAPSHOT_INVALID,accepted,
            HttpResponse(200,mapOf("Content-Type" to listOf("application/json")),"{}".toByteArray()))
    }

    @Test fun localOfflineCopyIsNotLiveAndIsBoundToAuthenticatedLanCeiling() {
        val lan=PersonalReaderPair.parse(lanCode(),"")
        val snapshot=PersonalReaderSnapshot(now,listOf(PersonalReaderCase("SYN_CASE","SYN_COURT","","")))
        val access=PersonalReaderAccess(now,now+7200,now+60)
        val result=PersonalReaderResult(access,null,snapshot,localOnly=true)
        val copy=PersonalLanOfflinePolicy.capture(lan,result,now)!!
        assertEquals(lan.monitorBinding(),copy.binding)
        assertEquals(now+7200,copy.offlineUntil)
        assertFalse(PersonalReaderDisplayPolicy.accessCurrent(access,now+60))
        assertTrue(PersonalLanOfflinePolicy.current(copy,now+60))
        assertTrue(PersonalLanOfflinePolicy.current(copy,now+7199))
        assertFalse(PersonalLanOfflinePolicy.current(copy,now+7200))
        assertFalse(PersonalLanOfflinePolicy.current(copy,now-1))
        assertFalse(PersonalLanOfflinePolicy.current(copy.copy(offlineUntil=now+7201),now))
        assertNull(PersonalLanOfflinePolicy.capture(lan,result,now+60))
        assertNull(PersonalLanOfflinePolicy.capture(lan,result.copy(localOnly=false),now))
        assertNull(PersonalLanOfflinePolicy.capture(pair(),result,now))
        assertEquals(now+300,PersonalLanOfflinePolicy.capture(lan,
            result.copy(access=access.copy(subscriptionUntil=now+300)),now)!!.offlineUntil)
    }

    @Test fun encryptedLocalOfflineCopyRejectsOtherPairExpiryAndExplicitRemoval() {
        val lan=PersonalReaderPair.parse(lanCode(),"")
        val snapshot=PersonalReaderSnapshot(now,listOf(PersonalReaderCase("SYN_CASE","SYN_COURT","","")))
        val result=PersonalReaderResult(PersonalReaderAccess(now,now+7200,now+60),null,snapshot,localOnly=true)
        val cached=PersonalLanOfflinePolicy.capture(lan,result,now)!!
        val key=SyncKey(ByteArray(32){it.toByte()})
        val cipher=object:PairingCipher{
            override fun seal(plaintext:ByteArray)=key.seal(plaintext)
            override fun open(blob:ByteArray)=key.open(blob)
        }
        var disk:ByteArray?=null
        val storage=object:PersonalReaderStorage {
            override fun read()=disk?.copyOf()
            override fun write(blob:ByteArray){disk=blob.copyOf()}
            override fun delete(){disk=null}
        }
        val store=EncryptedPersonalLanSnapshotStore(storage,cipher)
        store.save(cached)
        assertFalse(String(disk!!,Charsets.UTF_8).contains("SYN_CASE"))
        assertFalse(cached.toString().contains("SYN_CASE"))
        assertEquals(cached,store.load(cached.binding,now+100))
        val other=PersonalReaderPair.parse(lanCode("192.168.10.3"),"")
        assertNull(store.load(other.monitorBinding()!!,now+100));assertNull(disk)
        store.save(cached)
        assertNull(store.load(cached.binding,now+7200));assertNull(disk)
        store.save(cached)
        assertNull(store.load(cached.binding,now-1));assertNull(disk)
        store.save(cached);store.disconnect();assertNull(disk)
    }

    @Test fun negotiatedLanSchema4IsStrictAndRelayRejectsIt() {
        val lan=PersonalReaderPair.parse(lanCode(),"").claimed("pl1_"+"A".repeat(43))
        assertEquals("4",PersonalReaderProtocol.request(lan).headers["X-CourtMon-Snapshot-Schema"])
        assertNull(PersonalReaderProtocol.request(pair()).headers["X-CourtMon-Snapshot-Schema"])
        val row=(envelope["items"] as JsonArray)[0] as JsonObject
        val upload=str(row,"upload_id")
        val blob=java.util.Base64.getDecoder().decode(str(row,"blob_b64"))
        val source=Json.parseToJsonElement(String(lan.open(blob,upload),Charsets.UTF_8)) as JsonObject
        val fields=(source["cases"] as JsonArray)[0] as JsonObject
        val valid=JsonObject(fields.toMutableMap().apply{
            put("case_ref",JsonPrimitive("a".repeat(64)))
            put("public_url",JsonPrimitive("https://kad.arbitr.ru/Card/01234567-89ab-cdef-0123-456789abcdef"))
        })
        val keyRaw=java.net.URLDecoder.decode(code.substringAfter("k=").substringBefore('&'),"UTF-8")
        val key=java.util.Base64.getUrlDecoder().decode(keyRaw)
        fun make(rows:List<JsonObject>,version:Int=4):ByteArray {
            val obj=JsonObject(source.toMutableMap().apply{
                put("v",JsonPrimitive(version)); put("cases",JsonArray(rows))
            })
            val cipher=javax.crypto.Cipher.getInstance("AES/GCM/NoPadding")
            val nonce=ByteArray(12){(it+33).toByte()}
            cipher.init(javax.crypto.Cipher.ENCRYPT_MODE,javax.crypto.spec.SecretKeySpec(key,"AES"),javax.crypto.spec.GCMParameterSpec(128,nonce))
            cipher.updateAAD("courtmon-personal/3|${lan.node}|$upload".toByteArray(Charsets.US_ASCII))
            val sealed=nonce+cipher.doFinal(raw(obj))
            val sha=java.security.MessageDigest.getInstance("SHA-256").digest(sealed)
                .joinToString(""){ "%02x".format(it.toInt() and 255) }
            val item=JsonObject(row.toMutableMap().apply{
                put("blob_b64",JsonPrimitive(java.util.Base64.getEncoder().encodeToString(sealed)))
                put("sha256",JsonPrimitive(sha))
            })
            val access=JsonObject((envelope["access"] as JsonObject).toMutableMap().apply{
                put("access_until",JsonPrimitive(now+60))
            })
            return raw(JsonObject(envelope.toMutableMap().apply{
                put("access",access);put("items",JsonArray(listOf(item)))
            }))
        }
        val snap=PersonalReaderProtocol.decode(make(listOf(valid,fields)),lan,null,now).snapshot!!
        assertEquals("a".repeat(64),snap.cases[0].caseRef)
        assertTrue(PublicMonitorLink.eligible(snap.cases[0]))
        assertFalse(PublicMonitorLink.eligible(snap.cases[1]))
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(make(listOf(valid)),pair(),null,now)}
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(make(listOf(valid,valid)),lan,null,now)}
        val invalid=JsonObject(valid.toMutableMap().apply{put("public_url",JsonPrimitive("https://evil.invalid/Card/foo"))})
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(make(listOf(invalid)),lan,null,now)}
        val names=(1..501).map{JsonPrimitive("SYN_PLAINTIFF_$it")}
        val details=JsonObject(mapOf("hearing_type" to JsonPrimitive("preliminary"),"hearing_date" to JsonPrimitive("2027-01-15"),
            "hearing_time" to JsonPrimitive("00:00"),"room" to JsonPrimitive("SYN_ROOM"),"plaintiffs" to JsonArray(names),
            "defendants" to JsonArray(listOf(JsonPrimitive("SYN_DEFENDANT"))),"participants_complete" to JsonPrimitive(true),
            "plaintiff_total" to JsonPrimitive(501)))
        fun withDetails(d:JsonObject)=JsonObject(valid.toMutableMap().apply{put("details",d)})
        val detailed=withDetails(details)
        val upgraded=PersonalReaderProtocol.decode(make(listOf(detailed,fields),5),lan,null,now,true).snapshot!!
        val observed=upgraded.cases[0].details!!
        assertEquals(501,observed.plaintiffs.size);assertEquals(501,observed.plaintiffTotal)
        assertEquals("00:00",observed.hearingTime);assertEquals("preliminary",observed.hearingType)
        assertNull(upgraded.cases[1].details);assertFalse(observed.toString().contains("SYN_PLAINTIFF"))
        assertNull(upgraded.withoutDetails().cases[0].details)
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(make(listOf(detailed),5),lan,null,now)}
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(make(listOf(detailed),5),pair(),null,now,true)}
        denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(make(listOf(detailed),4),lan,null,now,true)}
        for(bad in listOf(
            JsonObject(details.toMutableMap().apply{put("private_note",JsonPrimitive("NEVER"))}),
            JsonObject(details.toMutableMap().apply{put("hearing_date",JsonPrimitive("2027-02-30"))}),
            JsonObject(details.toMutableMap().apply{put("hearing_time",JsonPrimitive("24:00"))}),
            JsonObject(details.toMutableMap().apply{put("plaintiff_total",JsonPrimitive(500))}),
            JsonObject(details.toMutableMap().apply{put("participants_complete",JsonPrimitive("true"))})
        ))denied(PersonalReadKind.INVALID_RESPONSE){PersonalReaderProtocol.decode(make(listOf(withDetails(bad)),5),lan,null,now,true)}
        val attempted=mutableListOf<String?>()
        val legacy=object:HttpTransport{
            override fun execute(request:HttpRequest,maxResponseBytes:Int):HttpResponse{
                val schema=request.headers["X-CourtMon-Snapshot-Schema"];attempted.add(schema)
                if(schema=="5")return HttpResponse(400)
                return HttpResponse(200,mapOf("Content-Type" to listOf("application/json")),make(listOf(valid)))
            }
        }
        assertNull(PersonalReaderProtocol.fetch(lan,null,legacy,now,publicDetails=true).snapshot!!.cases[0].details)
        assertEquals(listOf("5","4"),attempted)
        assertEquals("4",PersonalReaderProtocol.request(lan).headers["X-CourtMon-Snapshot-Schema"])
        assertNull(PersonalReaderProtocol.request(pair(),true).headers["X-CourtMon-Snapshot-Schema"])
    }
}
