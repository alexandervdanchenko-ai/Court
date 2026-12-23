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
        s.disconnect();assertNull(s.load())
    }
}
