package ru.danchenko.courtmonitor.core

import java.net.URI
import java.net.URLDecoder
import java.net.URLEncoder
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.Base64
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

enum class PersonalReadKind(val message: String) {
    INVALID_PAIR("Код личного подключения не принят."),
    INVALID_RESPONSE("Ответ личной синхронизации не прошёл проверку."),
    UNAVAILABLE("Личная синхронизация недоступна. Повторите проверку позже."),
    ACCESS_DENIED("Доступ истёк или отозван. Подключите телефон заново на ПК."),
    ROLLBACK("Получен устаревший снимок. Сведения не обновлены."),
}
class PersonalReadException(val kind: PersonalReadKind) : Exception(kind.message)

private fun invalidPair(): Nothing = throw PersonalReadException(PersonalReadKind.INVALID_PAIR)
private fun invalidResponse(): Nothing = throw PersonalReadException(PersonalReadKind.INVALID_RESPONSE)
private fun rollback(): Nothing = throw PersonalReadException(PersonalReadKind.ROLLBACK)
private val plainJson = Json { ignoreUnknownKeys = false; isLenient = false }
private fun strictJson(bytes: ByteArray): JsonObject {
    val decoded=Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
    return plainJson.parseToJsonElement(decoded) as? JsonObject ?: invalidResponse()
}
private fun JsonObject.exact(vararg fields:String) {
    if (keys!=fields.toSet()) invalidResponse()
}
private fun JsonObject.string(name:String):String {
    val v=get(name) as? JsonPrimitive ?: invalidResponse()
    if (!v.isString) invalidResponse()
    return v.content
}
private fun JsonObject.integer(name:String):Long {
    val v=get(name) as? JsonPrimitive ?: invalidResponse()
    val n=v.content.toLongOrNull() ?: invalidResponse()
    if (v.isString || n.toString()!=v.content) invalidResponse()
    return n
}
private fun JsonObject.obj(name:String)=get(name) as? JsonObject ?: invalidResponse()
private fun JsonObject.array(name:String)=get(name) as? JsonArray ?: invalidResponse()

/** Separate v3 only: no legacy firm activation, arbitrary endpoint or write scope. */
class PersonalReaderPair private constructor(
    val origin:URI,val node:String,val device:String,
    internal val token:String,private val key:ByteArray,
    internal val lanPin:String? = null,
) {
    val isLan:Boolean get()=lanPin!=null
    /** Scoped local selection survives token rotation, not another PC pairing. */
    fun monitorBinding():String? {
        if(!isLan)return null
        val digest=MessageDigest.getInstance("SHA-256")
        digest.update(("courtmon-local-monitor/1|$origin|$node|$device|$lanPin|").toByteArray(Charsets.UTF_8))
        digest.update(key)
        return digest.digest().joinToString(""){ "%02x".format(it.toInt() and 255) }
    }
    override fun toString() = "PersonalReaderPair(redacted)"

    // The ciphertext is bound to the origin/node/key, not to the spelling of
    // the QR or a rotating bearer token. Re-entering it cannot reset a cursor.
    internal fun sameSnapshotLineage(other:PersonalReaderPair):Boolean =
        origin==other.origin && node==other.node && lanPin==other.lanPin && MessageDigest.isEqual(key,other.key)

    internal fun open(blob:ByteArray,uploadID:String):ByteArray {
        if (blob.size !in 28..(PersonalReaderProtocol.MAX_PLAIN_BYTES+28)) invalidResponse()
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE,SecretKeySpec(key,"AES"),GCMParameterSpec(128,blob.copyOfRange(0,12)))
        cipher.updateAAD("courtmon-personal/3|$node|$uploadID".toByteArray(Charsets.US_ASCII))
        return cipher.doFinal(blob,12,blob.size-12)
    }

    internal fun claimed(newToken:String):PersonalReaderPair {
        if(!isLan || !newToken.matches(Regex("pl1_[A-Za-z0-9_-]{43}"))) invalidResponse()
        return PersonalReaderPair(origin,node,device,newToken,key.copyOf(),lanPin)
    }

    /** Persist only after the authenticated one-time claim and snapshot succeed. */
    internal fun storedLanCode():String {
        if(!isLan || !token.startsWith("pl1_")) invalidResponse()
        val values=linkedMapOf("v" to "4","r" to origin.toString(),"n" to node,"d" to device,
            "t" to token,"k" to Base64.getUrlEncoder().withoutPadding().encodeToString(key),
            "fp" to lanPin!!)
        return "courtmon://pair-personal?"+values.entries.joinToString("&"){
            it.key+"="+URLEncoder.encode(it.value,"UTF-8")
        }
    }

    companion object {
        private fun lanOrigin(raw:String):URI {
            val u=origin(raw)
            val host=u.host
            if(!host.matches(Regex("(0|[1-9][0-9]{0,2})(\\.(0|[1-9][0-9]{0,2})){3}"))) invalidPair()
            val p=host.split('.').map{it.toInt()}
            if(p.any{it !in 0..255} || !(p[0]==10 || (p[0]==172 && p[1] in 16..31) ||
                (p[0]==192 && p[1]==168))) invalidPair()
            val port=URI(raw).port
            if(port !in 1..65535)invalidPair()
            return URI("https",null,host,port,null,null,null)
        }
        private fun origin(raw:String):URI {
            if (raw.length>256 || !raw.matches(Regex("https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?"))) invalidPair()
            val u=URI(raw)
            if (u.scheme!="https" || u.host.isNullOrEmpty() || u.userInfo!=null || u.query!=null ||
                u.fragment!=null || u.path !in listOf("","/") ||
                (u.port!=-1 && u.port !in 1..65535)) invalidPair()
            return URI("https",null,u.host.lowercase(),if(u.port==443) -1 else u.port,null,null,null)
        }

        /** trustedOrigin must come from the signed app build, not from QR or preferences. */
        fun parse(code:String,trustedOrigin:String):PersonalReaderPair {
            try {
                if (code.toByteArray(Charsets.UTF_8).size>2048) invalidPair()
                val u=URI(code)
                if (u.scheme!="courtmon" || u.host!="pair-personal" || u.path!="" ||
                    u.userInfo!=null || u.port!=-1 || u.fragment!=null) invalidPair()
                val items=u.rawQuery?.split('&') ?: invalidPair()
                if (items.size !in 6..7) invalidPair()
                val values=mutableMapOf<String,String>()
                items.forEach { raw ->
                    val kv=raw.split('=',limit=2)
                    if (kv.size!=2) invalidPair()
                    val k=URLDecoder.decode(kv[0],"UTF-8")
                    val v=URLDecoder.decode(kv[1],"UTF-8")
                    if (k !in setOf("v","r","n","d","t","k","fp") || v.isEmpty() || values.put(k,v)!=null) invalidPair()
                }
                val n=values["n"] ?: invalidPair()
                val d=values["d"] ?: invalidPair()
                val t=values["t"] ?: invalidPair()
                val k=values["k"] ?: invalidPair()
                val version=values["v"]
                val isLan=version=="4"
                val expected=if(isLan)lanOrigin(values["r"] ?: invalidPair()) else origin(trustedOrigin)
                val pin=if(isLan)PairInfo.validSpkiPin(values["fp"] ?: invalidPair()) ?: invalidPair() else null
                if ((isLan && (items.size!=7 || !t.matches(Regex("(pq1_|pl1_)[A-Za-z0-9_-]{43}")))) ||
                    (!isLan && (version!="3" || items.size!=6 || "fp" in values ||
                        origin(values["r"] ?: invalidPair())!=expected || !t.matches(Regex("ps1_[A-Za-z0-9_-]{43}")))) ||
                    !n.matches(Regex("[A-Za-z0-9_-]{3,40}")) || !d.matches(Regex("[A-Za-z0-9_-]{16,64}")) ||
                    !k.matches(Regex("[A-Za-z0-9_-]{43}"))) invalidPair()
                val key=Base64.getUrlDecoder().decode(k)
                if (key.size!=32 || Base64.getUrlEncoder().withoutPadding().encodeToString(key)!=k) invalidPair()
                return PersonalReaderPair(expected,n,d,t,key,pin)
            } catch (error:PersonalReadException) { throw error }
            catch (_:Exception) { invalidPair() }
        }
    }
}

data class PersonalReaderAccess(val checkedAt:Long,val subscriptionUntil:Long,val accessUntil:Long)
@Serializable
data class PersonalReaderCase(val number:String,val courtName:String,val instance:String,val nextHearing:String,
    val caseRef:String?=null,val publicUrl:String?=null,val uid:String?=null) {
    override fun toString() = "PersonalReaderCase(redacted)"
}
data class PersonalReaderSnapshot(val generated:Long,val cases:List<PersonalReaderCase>) {
    override fun toString() = "PersonalReaderSnapshot(redacted)"
}
data class PersonalReaderCursor(val sequence:Long,val uploadID:String,val sha256:String,val generated:Long)
data class PersonalReaderResult(val access:PersonalReaderAccess,val cursor:PersonalReaderCursor?,val snapshot:PersonalReaderSnapshot?,
    val pairingCode:String?=null,val localOnly:Boolean=false) {
    override fun toString()="PersonalReaderResult(redacted)"
}

/** Foreground display policy. A stale snapshot is last-known only, not current monitoring. */
object PersonalReaderDisplayPolicy {
    const val STALE_AFTER_SECONDS=3600L

    fun accessCurrent(access:PersonalReaderAccess,now:Long):Boolean =
        now in 1L..4_102_444_800L && access.checkedAt>0 &&
            access.checkedAt in (now-300)..(now+300) &&
            access.accessUntil>now && access.accessUntil>access.checkedAt &&
            access.accessUntil<=access.subscriptionUntil

    fun snapshotStale(snapshot:PersonalReaderSnapshot,now:Long):Boolean =
        snapshot.generated<=0 || now-snapshot.generated>STALE_AFTER_SECONDS
}

object PersonalReaderProtocol {
    const val MAX_PLAIN_BYTES=4*1024*1024
    const val MAX_RESPONSE_BYTES=6*1024*1024
    private val digestPattern=Regex("[0-9a-f]{64}")
    private fun canonicalID(value:String)=UUID.fromString(value).toString()==value

    fun replacementCursor(newPair:PersonalReaderPair,previous:PersonalReaderRecord?,
                          trustedOrigin:String):PersonalReaderCursor? {
        if(previous==null)return null
        val oldPair=PersonalReaderPair.parse(previous.code,trustedOrigin)
        return if(newPair.sameSnapshotLineage(oldPair)) previous.cursor else null
    }

    fun request(pair:PersonalReaderPair):HttpRequest {
        if(pair.isLan && !pair.token.startsWith("pl1_"))invalidPair()
        val path=if(pair.isLan)"/api/personal/snapshot" else "/api/sync/snapshot"
        val url=URI("https",null,pair.origin.host,pair.origin.port,path,
            "node_id=${pair.node}&after=0",null)
        val headers=mutableMapOf("Authorization" to "Bearer ${pair.token}",
            "X-CourtMon-Install-Id" to pair.device,"Accept" to "application/json","Cache-Control" to "no-store")
        if(pair.isLan)headers["X-CourtMon-Snapshot-Schema"]="4"
        return HttpRequest(url,"GET",headers)
    }
    fun fetch(pair:PersonalReaderPair,previous:PersonalReaderCursor?,
              transport:HttpTransport?=null,now:Long?=null,
              completionClock:()->Long={System.currentTimeMillis()/1000}):PersonalReaderResult {
        val channel=transport ?: if(pair.isLan)HttpsTransport.personalLan(pair.lanPin!!) else HttpsTransport.relay()
        var reader=pair
        var pairedCode:String?=null
        if(pair.isLan && pair.token.startsWith("pq1_")) {
            val url=URI("https",null,pair.origin.host,pair.origin.port,"/api/personal/pair",null,null)
            val claim=HttpRequest(url,"POST",mapOf("Authorization" to "Bearer ${pair.token}",
                "X-CourtMon-Install-Id" to pair.device,"Accept" to "application/json","Content-Length" to "0"))
            val result=try{NetworkHttp.perform(channel,claim,1024)}
                catch(_:Exception){throw PersonalReadException(PersonalReadKind.UNAVAILABLE)}
            if(result.status in setOf(401,403))throw PersonalReadException(PersonalReadKind.ACCESS_DENIED)
            if(result.status!=200 || result.header("Content-Type")?.substringBefore(';')?.trim()?.lowercase()!="application/json")
                invalidResponse()
            val token=try{
                val body=strictJson(result.body);body.exact("token");body.string("token")
            }catch(_:Exception){invalidResponse()}
            reader=pair.claimed(token)
            pairedCode=reader.storedLanCode()
        }
        val response=try { NetworkHttp.perform(channel,request(reader),MAX_RESPONSE_BYTES) }
        catch (_:Exception) { throw PersonalReadException(PersonalReadKind.UNAVAILABLE) }
        if (response.status in setOf(401,403)) throw PersonalReadException(PersonalReadKind.ACCESS_DENIED)
        if (response.status!=200) throw PersonalReadException(PersonalReadKind.UNAVAILABLE)
        if (response.header("Content-Type")?.substringBefore(';')?.trim()?.lowercase()!="application/json") invalidResponse()
        // Evaluate freshness when the response arrives, not before network I/O.
        return decode(response.body,reader,previous,now ?: completionClock()).copy(pairingCode=pairedCode,localOnly=reader.isLan)
    }
    fun decode(data:ByteArray,pair:PersonalReaderPair,previous:PersonalReaderCursor?,now:Long):PersonalReaderResult {
        try {
            if (data.isEmpty() || data.size>MAX_RESPONSE_BYTES || now<=0 || now>4_102_444_800L) invalidResponse()
            val env=strictJson(data)
            env.exact("access","items")
            val access=env.obj("access")
            access.exact("checked_at","subscription_until","access_until")
            val checked=access.integer("checked_at")
            val paid=access.integer("subscription_until")
            val until=access.integer("access_until")
            if (checked<=0 || checked>now+300 || checked<now-300 || until<=checked ||
                until>paid || until-checked>31*86400 || (pair.isLan && until-checked>60)) invalidResponse()
            if (until<=now) throw PersonalReadException(PersonalReadKind.ACCESS_DENIED)
            val a=PersonalReaderAccess(checked,paid,until)
            val rows=env.array("items")
            if (rows.size>1) invalidResponse()
            if (rows.isEmpty()) {
                if (previous!=null) rollback()
                return PersonalReaderResult(a,null,null)
            }
            val row=rows[0] as? JsonObject ?: invalidResponse()
            row.exact("node_id","server_seq","upload_id","sha256","received_at","blob_b64")
            val node=row.string("node_id")
            val seq=row.integer("server_seq")
            val uid=row.string("upload_id")
            val hash=row.string("sha256")
            if (node!=pair.node || seq<=0 || !canonicalID(uid) || !hash.matches(digestPattern) ||
                row.string("received_at").toByteArray().size>64) invalidResponse()
            if (previous!=null) {
                if (seq<previous.sequence) rollback()
                if (seq==previous.sequence && (uid!=previous.uploadID || hash!=previous.sha256)) rollback()
                if (seq>previous.sequence && uid==previous.uploadID) rollback()
            }
            val blob=StrictBase64.decode(row.string("blob_b64"),MAX_PLAIN_BYTES+28)
            if (blob.size<28) invalidResponse()
            val actual=MessageDigest.getInstance("SHA-256").digest(blob).joinToString("") { "%02x".format(it.toInt() and 255) }
            if (actual!=hash) invalidResponse()
            val plaintext=pair.open(blob,uid)
            if (plaintext.size>MAX_PLAIN_BYTES) invalidResponse()
            val obj=strictJson(plaintext)
            obj.exact("v","node","upload_id","generated","cases")
            val generated=obj.integer("generated")
            val version=obj.integer("v")
            if ((version!=3L && !(pair.isLan && version==4L)) || obj.string("node")!=node || obj.string("upload_id")!=uid ||
                generated<=0 || generated>checked+300) invalidResponse()
            if (previous!=null && generated<previous.generated) rollback()
            val refs=mutableSetOf<String>()
            val cases=obj.array("cases").map { item ->
                val c=item as? JsonObject ?: invalidResponse()
                val base=setOf("number","court_name","instance","next_hearing")
                val monitor=c.keys!=base
                if(monitor && (version!=4L || c.keys !in listOf(base+setOf("case_ref","public_url"),base+setOf("case_ref","public_url","uid"))))
                    invalidResponse()
                val fields=listOf(c.string("number"),c.string("court_name"),c.string("instance"),c.string("next_hearing"))
                if (fields.any { Character.codePointCount(it,0,it.length)>512 }) invalidResponse()
                val ref=if(monitor)c.string("case_ref") else null
                val url=if(monitor)c.string("public_url") else null
                val judicialUid=if("uid" in c)c.string("uid") else null
                if(monitor && (!PublicMonitorLink.validRef(ref) || PublicMonitorLink.safeUrl(url)==null ||
                    !PublicMonitorLink.validUid(judicialUid) || !refs.add(ref!!))) invalidResponse()
                PersonalReaderCase(fields[0],fields[1],fields[2],fields[3],ref,url,judicialUid)
            }
            return PersonalReaderResult(a,PersonalReaderCursor(seq,uid,hash,generated),PersonalReaderSnapshot(generated,cases))
        } catch (error:PersonalReadException) { throw error }
        catch (_:Exception) { invalidResponse() }
    }
}

/** Atomically sealed code + cursor, no plaintext snapshot. Storage stays app-local. */
interface PersonalReaderStorage : BlobStorage {
    fun delete()
}
class PersonalReaderRecord(val code:String,val cursor:PersonalReaderCursor?) {
    override fun toString() = "PersonalReaderRecord(redacted)"
}
class EncryptedPersonalReaderStore(private val storage:PersonalReaderStorage,private val cipher:PairingCipher) {
    @Synchronized fun load():PersonalReaderRecord? {
        try {
            val blob=storage.read() ?: return null
            if (blob.size !in 28..8192) invalidPair()
            val plain=cipher.open(blob)
            if (plain.size>4096) invalidPair()
            val obj=strictJson(plain)
            obj.exact("code","cursor")
            val c=obj["cursor"]
            val cursor=if(c==JsonNull) null else {
                val v=c as? JsonObject ?: invalidPair()
                v.exact("sequence","uploadID","sha256","generated")
                val value=PersonalReaderCursor(v.integer("sequence"),v.string("uploadID"),v.string("sha256"),v.integer("generated"))
                if(value.sequence<=0 || value.generated<=0 || UUID.fromString(value.uploadID).toString()!=value.uploadID ||
                    !value.sha256.matches(Regex("[0-9a-f]{64}"))) invalidPair()
                value
            }
            val code=obj.string("code")
            if(code.toByteArray(Charsets.UTF_8).size !in 1..2048) invalidPair()
            return PersonalReaderRecord(code,cursor)
        } catch (_:Exception) { invalidPair() }
    }
    @Synchronized fun save(record:PersonalReaderRecord) {
        try {
            if(record.code.toByteArray(Charsets.UTF_8).size !in 1..2048) invalidPair()
            record.cursor?.let { c ->
                if(c.sequence<=0 || c.generated<=0 ||
                    UUID.fromString(c.uploadID).toString()!=c.uploadID ||
                    !c.sha256.matches(Regex("[0-9a-f]{64}"))) invalidPair()
            }
            val obj=buildJsonObject {
                put("code",record.code)
                put("cursor",record.cursor?.let { c -> buildJsonObject {
                    put("sequence",c.sequence);put("uploadID",c.uploadID);put("sha256",c.sha256);put("generated",c.generated)
                }} ?: JsonNull)
            }
            val plain=obj.toString().toByteArray(Charsets.UTF_8)
            if(plain.size>4096) invalidPair()
            val blob=cipher.seal(plain)
            if(blob.size !in 28..8192) invalidPair()
            storage.write(blob)
        } catch (_:Exception) { invalidPair() }
    }
    @Synchronized fun disconnect() {
        try { storage.delete() } catch (_:Exception) { invalidPair() }
    }
}
