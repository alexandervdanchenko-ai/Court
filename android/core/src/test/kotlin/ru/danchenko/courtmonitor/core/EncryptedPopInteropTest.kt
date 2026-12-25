package ru.danchenko.courtmonitor.core

import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.PublicKey
import java.security.Signature
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.X509EncodedKeySpec
import javax.crypto.KeyAgreement
import kotlinx.serialization.json.*
import org.bouncycastle.crypto.digests.SHA256Digest
import org.bouncycastle.crypto.generators.HKDFBytesGenerator
import org.bouncycastle.crypto.params.HKDFParameters
import org.junit.Assert.*
import org.junit.Test

/** JVM17 test only. Does not establish Android API26/actual device or Keystore
 * support for Ed25519/X25519. No provider substitution or app integration. */
class EncryptedPopInteropTest {
    private val domain="courtmonitor/lab-authenticated-link/1\u0000".toByteArray(Charsets.US_ASCII)
    private val fixture=Json.parseToJsonElement(requireNotNull(javaClass.getResourceAsStream("/encrypted-pop-lab-v1.json"))
        .bufferedReader(Charsets.UTF_8).use{it.readText()}).jsonObject
    private fun hash(bytes:ByteArray)=MessageDigest.getInstance("SHA-256").digest(bytes)
    private fun hex(bytes:ByteArray)=bytes.joinToString(""){"%02x".format(it.toInt() and 255)}
    private fun bytes(value:String):ByteArray {
        require(value.length%2==0 && value.matches(Regex("[0-9a-f]+")))
        return value.chunked(2).map{it.toInt(16).toByte()}.toByteArray()
    }
    private fun str(obj:JsonObject,key:String)=obj.getValue(key).jsonPrimitive.content
    private fun raw(key:String)=bytes(str(fixture,key))
    private fun transcript(data:JsonObject):ByteArray {
        require(data.keys==setOf("owner","role","session","device","previous","generation","fingerprint","client_eph","server_eph","server_fingerprint","nonce","issued","expires","grant_expires"))
        val ints=setOf("owner","role","issued","expires","grant_expires")
        for((k,v) in data){
            if(k in ints)require(v is JsonPrimitive && !v.isString && v.longOrNull!=null)
            else if(k=="previous" && v===JsonNull)continue
            else require(v is JsonPrimitive && v.isString && v.content.matches(Regex("[0-9a-f]{64}")))
        }
        require(data.getValue("owner").jsonPrimitive.long>0 && data.getValue("role").jsonPrimitive.long in 0L..1L)
        val issued=data.getValue("issued").jsonPrimitive.long
        val expires=data.getValue("expires").jsonPrimitive.long
        val grant=data.getValue("grant_expires").jsonPrimitive.long
        require(issued>0 && issued<expires && expires-issued<=60 && expires<=grant && grant-issued<=900)
        // Exact protocol values are ASCII hex or integer/null; lexicographic
        // key order + compact JSON matches Python canonical() for this schema.
        val ordered=JsonObject(data.toSortedMap())
        return domain+Json.encodeToString(JsonObject.serializer(),ordered).toByteArray(Charsets.UTF_8)
    }
    private fun xPublic(raw:ByteArray):PublicKey = KeyFactory.getInstance("X25519")
        .generatePublic(X509EncodedKeySpec(bytes("302a300506032b656e032100")+raw))
    private fun xPrivate(raw:ByteArray):PrivateKey = KeyFactory.getInstance("X25519")
        .generatePrivate(PKCS8EncodedKeySpec(bytes("302e020100300506032b656e04220420")+raw))
    private fun agree(private:PrivateKey,public:PublicKey):ByteArray=KeyAgreement.getInstance("X25519").run{
        init(private);doPhase(public,true);generateSecret()
    }
    private fun verify(raw:ByteArray,signature:ByteArray,message:ByteArray):Boolean=Signature.getInstance("Ed25519").run{
        initVerify(KeyFactory.getInstance("Ed25519").generatePublic(X509EncodedKeySpec(bytes("302a300506032b6570032100")+raw)))
        update(message);verify(signature)
    }
    private fun derive(shared:ByteArray,signed:ByteArray,label:String):ByteArray {
        val hkdf=HKDFBytesGenerator(SHA256Digest())
        hkdf.init(HKDFParameters(shared,hash(signed),domain+label.toByteArray(Charsets.US_ASCII)))
        return ByteArray(32).also{hkdf.generateBytes(it,0,it.size)}
    }
    private fun publicTestShared(data:JsonObject):ByteArray {
        // Public known-answer labels are NOT private keys, entropy or a real
        // device identity; their derived scalars exist only in this test.
        val labels=fixture.getValue("labels").jsonObject
        val client=hash(str(labels,"client").toByteArray(Charsets.US_ASCII))
        val server=hash(str(labels,"server").toByteArray(Charsets.US_ASCII))
        val xClient=xPrivate(client);val xServer=xPrivate(server)
        client.fill(0);server.fill(0)
        val base=ByteArray(32).also{it[0]=9}
        assertArrayEquals(bytes(str(data,"client_eph")),agree(xClient,xPublic(base)))
        assertArrayEquals(bytes(str(data,"server_eph")),agree(xServer,xPublic(base)))
        val one=agree(xClient,xPublic(bytes(str(data,"server_eph"))))
        val two=agree(xServer,xPublic(bytes(str(data,"client_eph"))))
        assertArrayEquals(one,two);two.fill(0)
        return one
    }
    private fun open(key:ByteArray,field:String):JsonElement=Json.parseToJsonElement(String(
        SyncKey(key).open(StrictBase64.decode(str(fixture,field),8192)),Charsets.UTF_8))

    @Test fun exactPublicPythonCanonicalTranscriptAndDistinctSignatures(){
        assertEquals("PUBLIC SYNTHETIC KNOWN-ANSWER TEST ONLY",str(fixture,"label"))
        assertEquals("0567f13b57291aa5e56aeebd6a2c1afa9a932ceb",str(fixture,"source"))
        val data=fixture.getValue("transcript").jsonObject;val signed=transcript(data)
        assertEquals(str(fixture,"transcriptHash"),hex(hash(signed)))
        assertEquals(str(data,"fingerprint"),hex(hash(raw("clientSigningPublic"))))
        assertEquals(str(data,"server_fingerprint"),hex(hash(raw("serverSigningPublic"))))
        val server="server/1\u0000".toByteArray(Charsets.US_ASCII)+signed
        val client="client/1\u0000".toByteArray(Charsets.US_ASCII)+signed
        assertTrue(verify(raw("serverSigningPublic"),raw("serverSignature"),server))
        assertTrue(verify(raw("clientSigningPublic"),raw("clientSignature"),client))
        assertFalse(verify(raw("serverSigningPublic"),raw("serverSignature"),client))
        assertFalse(verify(raw("clientSigningPublic"),raw("clientSignature"),server))
        assertFalse(verify(raw("clientSigningPublic"),raw("serverSignature"),server))
        val changed=JsonObject(data+mapOf("role" to JsonPrimitive(0)))
        assertFalse(verify(raw("serverSigningPublic"),raw("serverSignature"),"server/1\u0000".toByteArray()+transcript(changed)))
        assertThrows(IllegalArgumentException::class.java){transcript(JsonObject(data+mapOf("unknown" to JsonPrimitive(1))))}
    }
    @Test fun exactPythonX25519HkdfDirectionalAesGcmVectors(){
        val data=fixture.getValue("transcript").jsonObject;val signed=transcript(data)
        val shared=publicTestShared(data);val req=derive(shared,signed,"client-to-server");val res=derive(shared,signed,"server-to-client");shared.fill(0)
        try {
            assertFalse(req.contentEquals(res));assertEquals(str(fixture,"requestKeyHash"),hex(hash(req)))
            assertEquals(str(fixture,"responseKeyHash"),hex(hash(res)))
            assertEquals(fixture.getValue("requestPlain"),open(req,"requestPacket"))
            assertEquals(fixture.getValue("responsePlain"),open(res,"responsePacket"))
            assertEquals(fixture.getValue("confirmationPlain"),open(res,"confirmationPacket"))
            assertEquals(hex(hash(str(fixture,"requestPacket").toByteArray(Charsets.US_ASCII))),
                str(open(res,"responsePacket").jsonObject,"reply_to"))
            assertThrows(CoreException::class.java){open(res,"requestPacket")}
            assertThrows(CoreException::class.java){open(req,"responsePacket")}
            val damaged=StrictBase64.decode(str(fixture,"responsePacket"),8192).apply{this[lastIndex]=(this[lastIndex].toInt() xor 1).toByte()}
            assertThrows(CoreException::class.java){SyncKey(res).open(damaged)}
        }finally{req.fill(0);res.fill(0)}
    }
    @Test fun independentEphemeralJvmKeysAgreeWithoutProviderSubstitution(){
        val x=KeyPairGenerator.getInstance("X25519");val a=x.generateKeyPair();val b=x.generateKeyPair()
        val ab=agree(a.private,b.public);val ba=agree(b.private,a.public)
        assertArrayEquals(ab,ba);assertFalse(ab.all{it==0.toByte()});ab.fill(0);ba.fill(0)
        val ed=KeyPairGenerator.getInstance("Ed25519").generateKeyPair()
        val message="lab ephemeral proof only".toByteArray(Charsets.UTF_8)
        val signature=Signature.getInstance("Ed25519").run{initSign(ed.private);update(message);sign()}
        assertTrue(Signature.getInstance("Ed25519").run{initVerify(ed.public);update(message);verify(signature)})
    }
}
