package ru.danchenko.courtmonitor.core

import java.net.URI
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.Base64
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer

/**
 * Standalone admission boundary for a FUTURE separate commercial APK.
 * Not enabled in the existing personal own-PC app or any server endpoint.
 * Trusted issuer and key MUST come from that APK's generated build constants.
 * No bare LAN QR, legacy desktop/firm grant, unsigned timestamps or developer key.
 */
class CommercialMobileAdmission(
    trustedOrigin:String,
    issuerSpkiBase64:String,
    private val environment:String,
) {
    companion object {
        const val FORMAT="courtmon-mobile-entitlement/1"
        const val AUDIENCE="courtmon-commercial-android"
        const val MAX_PERMIT_TTL=300L
        private const val DEV_KEY="MCowBQYDK2VwAyEAuwKJ5BU1a9hnita4P+IgOKi4bltdK/MSVPZ9c+m53/0="
        private val hex=Regex("[0-9a-f]{64}")
        private val id=Regex("[A-Za-z0-9_-]{16,64}")
        private val node=Regex("[A-Za-z0-9_-]{3,40}")
        private val json=Json { ignoreUnknownKeys=false; isLenient=false }
        private val prefix=byteArrayOf(0x30,0x2a,0x30,0x05,0x06,0x03,0x2b,0x65,0x70,0x03,0x21,0x00)
        private fun deny():Nothing=throw PersonalReadException(PersonalReadKind.ACCESS_DENIED)

        private fun origin(raw:String):URI {
            if(raw.length>256 || !raw.matches(Regex("https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?")))deny()
            val u=URI(raw)
            if(u.scheme!="https" || u.host.isNullOrEmpty() || u.userInfo!=null || u.query!=null ||
                u.fragment!=null || u.path !in listOf("","/") ||
                (u.port!=-1 && u.port !in 1..65535))deny()
            // No IP literal/private LAN; local commercial simulation needs its own
            // separately generated sandbox APK/issuer policy, never a production fallback.
            val h=u.host.lowercase()
            if(!h.matches(Regex("(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}")))deny()
            return URI("https",null,h,if(u.port==443) -1 else u.port,null,null,null)
        }
        private fun decodePart(value:String,max:Int):ByteArray {
            if(value.isEmpty() || !value.matches(Regex("[A-Za-z0-9_-]+")) || value.length>max*2)deny()
            val bytes=Base64.getUrlDecoder().decode(value)
            if(bytes.size !in 1..max || Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)!=value)deny()
            return bytes
        }
        private fun string(o:JsonObject,k:String):String {
            val p=o[k] as? JsonPrimitive ?: deny()
            if(!p.isString)deny()
            return p.content
        }
        private fun number(o:JsonObject,k:String):Long {
            val p=o[k] as? JsonPrimitive ?: deny()
            val n=p.content.toLongOrNull() ?: deny()
            if(p.isString || n.toString()!=p.content)deny()
            return n
        }
        private fun bool(o:JsonObject,k:String):Boolean {
            val p=o[k] as? JsonPrimitive ?: deny()
            if(p.isString || p.content !in listOf("true","false"))deny()
            return p.content=="true"
        }
        private fun sha(value:String):String = MessageDigest.getInstance("SHA-256")
            .digest(value.toByteArray(Charsets.US_ASCII))
            .joinToString(""){ "%02x".format(it.toInt() and 255) }
    }
    private val issuer=try{origin(trustedOrigin)}catch(_:Exception){deny()}
    private val key:Ed25519PublicKeyParameters
    init {
        if(environment !in setOf("live","sandbox") || issuerSpkiBase64==DEV_KEY)deny()
        key=try {
            val der=Base64.getDecoder().decode(issuerSpkiBase64)
            if(Base64.getEncoder().encodeToString(der)!=issuerSpkiBase64 ||
                der.size!=44 || !prefix.indices.all{der[it]==prefix[it]})deny()
            Ed25519PublicKeyParameters(der.copyOfRange(prefix.size,der.size),0)
        }catch(_:Exception){deny()}
    }

    /** Must be used before any transport/record replacement in commercial UI. */
    fun parsePair(code:String):PersonalReaderPair {
        val pair=PersonalReaderPair.parse(code,issuer.toString())
        if(pair.isLan || pair.origin!=issuer || !pair.token.startsWith("ps1_"))deny()
        return pair
    }

    enum class Operation { READ_SNAPSHOT, VIEW_SNAPSHOT, MONITOR_PUBLIC, SEND, PAYMENT }
    class Permit internal constructor(
        val accountBinding:String,val generation:String,val issuedAt:Long,
        val accessUntil:Long,val subscriptionUntil:Long,
        internal val readerHash:String,
    ) {
        override fun toString()="CommercialMobilePermit(redacted)"
    }

    /**
     * New, not yet deployed contract: canonical JSON payload b64url + "." +
     * raw Ed25519 signature b64url, no padding, fixed algorithm. Domain-separated
     * signature over ASCII "courtmon-commercial-mobile/1|" followed by exact
     * canonical UTF-8 bytes. The permit comes from authenticated issuer response,
     * not QR, client preferences, a local reader or a legacy signed role.
     *
     * Call each time before render/lookup/network read; a fresh call is mandatory
     * after resume. Caller must also enforce monotonic freshness and invalidate
     * on replacement/logout/revoke, and never cache a commercial snapshot past
     * this grant. This pure verifier does not issue or renew a grant.
     */
    fun requirePermit(pair:PersonalReaderPair,signed:String,now:Long,op:Operation,
                      userMonitorEnabled:Boolean=false,previous:Permit?=null):Permit {
        try {
            if(pair.isLan || pair.origin!=issuer || !pair.token.startsWith("ps1_") ||
                op in setOf(Operation.SEND,Operation.PAYMENT) || now !in 1L..4_102_444_800L ||
                signed.length>12000)deny()
            val parts=signed.split('.')
            if(parts.size!=2)deny()
            val bytes=decodePart(parts[0],8192)
            val signature=decodePart(parts[1],64)
            if(signature.size!=64)deny()
            val signer=Ed25519Signer()
            signer.init(false,key)
            val domain="courtmon-commercial-mobile/1|".toByteArray(Charsets.US_ASCII)
            signer.update(domain,0,domain.size)
            signer.update(bytes,0,bytes.size)
            if(!signer.verifySignature(signature))deny()
            val decoded=Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
            val p=json.parseToJsonElement(decoded) as? JsonObject ?: deny()
            // Require byte-exact canonical fields, no duplicates, alternate encodings
            // or unsigned values synthesized by different JSON parsers.
            if(!MessageDigest.isEqual(PersistentJson.bytes(p),bytes) ||
                p.keys!=setOf("format","audience","environment","issuer","account_binding","generation",
                    "device_id","node_id","reader_hash","scope","status","issued_at","access_until",
                    "subscription_until","monitor_public"))deny()
            val account=string(p,"account_binding")
            val generation=string(p,"generation")
            val device=string(p,"device_id")
            val targetNode=string(p,"node_id")
            val tokenHash=string(p,"reader_hash")
            if(string(p,"format")!=FORMAT || string(p,"audience")!=AUDIENCE ||
                string(p,"environment")!=environment || string(p,"issuer")!=issuer.toString() ||
                !hex.matches(account) || !hex.matches(generation) || !hex.matches(tokenHash) ||
                !id.matches(device) || device!=pair.device || !node.matches(targetNode) || targetNode!=pair.node ||
                !MessageDigest.isEqual(tokenHash.toByteArray(Charsets.US_ASCII),sha(pair.token).toByteArray(Charsets.US_ASCII)) ||
                string(p,"scope")!="mobile_read" || string(p,"status")!="active")deny()
            val issued=number(p,"issued_at")
            val until=number(p,"access_until")
            val paid=number(p,"subscription_until")
            val monitor=bool(p,"monitor_public")
            if(issued<=0 || issued>now || now>=until || until<=issued || until-issued>MAX_PERMIT_TTL ||
                until>paid || paid>4_102_444_800L ||
                (op==Operation.MONITOR_PUBLIC && (!monitor || !userMonitorEnabled)) ||
                (previous!=null && (previous.accountBinding!=account || previous.generation!=generation ||
                    previous.readerHash!=tokenHash || issued<previous.issuedAt)))deny()
            return Permit(account,generation,issued,until,paid,tokenHash)
        }catch(e:PersonalReadException){throw e}
        catch(_:Exception){deny()}
    }
}
