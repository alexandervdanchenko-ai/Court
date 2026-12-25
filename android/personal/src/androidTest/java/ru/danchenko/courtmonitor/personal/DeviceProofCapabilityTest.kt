package ru.danchenko.courtmonitor.personal

import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.util.Log
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.security.KeyFactory
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.MessageDigest
import java.security.PrivateKey
import java.security.PublicKey
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import java.security.spec.PKCS8EncodedKeySpec
import java.security.spec.X509EncodedKeySpec
import java.util.UUID
import javax.crypto.KeyAgreement
import kotlinx.serialization.json.*
import org.bouncycastle.crypto.digests.SHA256Digest
import org.bouncycastle.crypto.generators.HKDFBytesGenerator
import org.bouncycastle.crypto.params.HKDFParameters
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.SyncKey
import ru.danchenko.courtmonitor.core.StrictBase64

/** Explicit future device acceptance only. Never run on an installed working
 * profile automatically; no network, accounts, data or production aliases. */
@RunWith(AndroidJUnit4::class)
class DeviceProofCapabilityTest {
    private val domain="courtmonitor/lab-authenticated-link/1\u0000".toByteArray(Charsets.US_ASCII)
    private fun optIn(){
        assumeTrue("NOT RUN: explicit deviceProofAcceptance=true required",
            InstrumentationRegistry.getArguments().getString("deviceProofAcceptance")=="true")
        if(Build.VERSION.SDK_INT<33)throw AssertionError("UNSUPPORTED: API ${Build.VERSION.SDK_INT}; Curve25519 KeyMint acceptance requires API33+; no fallback")
    }
    private fun hash(b:ByteArray)=MessageDigest.getInstance("SHA-256").digest(b)
    private fun hex(b:ByteArray)=b.joinToString(""){"%02x".format(it.toInt() and 255)}
    private fun bytes(s:String):ByteArray{
        require(s.length%2==0&&s.matches(Regex("[0-9a-f]+")))
        return s.chunked(2).map{it.toInt(16).toByte()}.toByteArray()
    }
    private fun str(obj:JsonObject,k:String)=obj.getValue(k).jsonPrimitive.content
    private fun vector():JsonObject {
        val raw=InstrumentationRegistry.getInstrumentation().context.assets.open("encrypted-pop-lab-v1.json").use{it.readBytes()}
        // Asset must be byte-identical to public JVM vector, not another edition.
        assertEquals("2e0e3e6978b34b5d18f4d7f478bd72bbbbc0605d80d6125730de2b4fb0a92094",hex(hash(raw)))
        return Json.parseToJsonElement(String(raw,Charsets.UTF_8)).jsonObject
    }
    private fun transcript(data:JsonObject)=domain+Json.encodeToString(JsonObject.serializer(),JsonObject(data.toSortedMap())).toByteArray(Charsets.UTF_8)
    private fun spkiRaw(public:PublicKey,prefix:String):ByteArray {
        val encoded=public.encoded ?: throw AssertionError("UNSUPPORTED: public SPKI unavailable")
        val head=bytes(prefix)
        assertTrue("Unexpected curve/public SPKI",encoded.size==head.size+32 && encoded.copyOfRange(0,head.size).contentEquals(head))
        return encoded.copyOfRange(head.size,encoded.size)
    }
    private fun keystoreKey(alias:String,curve:String,purpose:Int):KeyPair {
        // Android CTS Curve25519Test uses AndroidKeyStore EC generator with
        // curve-specific spec; this is not selecting a fallback curve/provider.
        val spec=KeyGenParameterSpec.Builder(alias,purpose).setAlgorithmParameterSpec(ECGenParameterSpec(curve))
        if(curve=="ed25519")spec.setDigests(KeyProperties.DIGEST_NONE)
        return KeyPairGenerator.getInstance("EC","AndroidKeyStore").run{initialize(spec.build());generateKeyPair()}
    }
    private fun checkKey(store:KeyStore,alias:String,purpose:Int,key:KeyPair){
        assertTrue(store.containsAlias(alias));assertTrue(key.public.encoded.contentEquals(store.getCertificate(alias).publicKey.encoded))
        val private=store.getKey(alias,null) as? PrivateKey ?: throw AssertionError("UNSUPPORTED: key handle unavailable")
        // Never call getEncoded() on opaque private handles, even for a test.
        assertNull("Private key format must not be exportable",private.format)
        val factory=KeyFactory.getInstance(if(purpose==KeyProperties.PURPOSE_AGREE_KEY)"XDH" else "EC","AndroidKeyStore")
        val info=factory.getKeySpec(private,KeyInfo::class.java)
        assertEquals(alias,info.keystoreAlias);assertEquals(purpose,info.purposes)
        // Security level is only a capability observation, not attestation.
        if(Build.VERSION.SDK_INT>=31)Log.i("CourtMonitorDeviceProof","API=${Build.VERSION.SDK_INT}, purpose=$purpose, securityLevel=${info.securityLevel}")
    }
    private fun agree(private:PrivateKey,public:PublicKey):ByteArray=KeyAgreement.getInstance("XDH").run{
        init(private);doPhase(public,true);generateSecret()
    }
    private fun signedVerify(public:PublicKey,message:ByteArray,signature:ByteArray)=Signature.getInstance("Ed25519").run{
        initVerify(public);update(message);verify(signature)
    }
    @Test fun nonExportableKeystoreCurve25519SupportsProofAndAgreement(){
        optIn()
        val store=KeyStore.getInstance("AndroidKeyStore").apply{load(null)}
        val run="courtmon-device-proof-instrumented-"+UUID.randomUUID().toString()
        val aliases=listOf("$run-sign","$run-x1","$run-x2")
        // Never replace an existing alias, and never enumerate/delete other entries.
        assertTrue(aliases.none{store.containsAlias(it)})
        try {
            val edPurpose=KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY
            val signer=keystoreKey(aliases[0],"ed25519",edPurpose)
            checkKey(store,aliases[0],edPurpose,signer)
            val xPurpose=KeyProperties.PURPOSE_AGREE_KEY
            val left=keystoreKey(aliases[1],"x25519",xPurpose);checkKey(store,aliases[1],xPurpose,left)
            val right=keystoreKey(aliases[2],"x25519",xPurpose);checkKey(store,aliases[2],xPurpose,right)
            val rawSign=spkiRaw(signer.public,"302a300506032b6570032100")
            val rawLeft=spkiRaw(left.public,"302a300506032b656e032100")
            val rawRight=spkiRaw(right.public,"302a300506032b656e032100")
            val data=JsonObject(vector().getValue("transcript").jsonObject+mapOf(
                "fingerprint" to JsonPrimitive(hex(hash(rawSign))),"client_eph" to JsonPrimitive(hex(rawLeft)),
                "server_eph" to JsonPrimitive(hex(rawRight))))
            val message="client/1\u0000".toByteArray(Charsets.US_ASCII)+transcript(data)
            val signature=Signature.getInstance("Ed25519").run{initSign(signer.private);update(message);sign()}
            assertEquals(64,signature.size)
            assertTrue("Keystore Ed25519 proof verification unavailable",signedVerify(signer.public,message,signature))
            assertFalse(signedVerify(signer.public,"server/1\u0000".toByteArray(Charsets.US_ASCII)+transcript(data),signature))
            val ab=agree(left.private,right.public);val ba=agree(right.private,left.public)
            try{assertEquals(32,ab.size);assertFalse(ab.all{it==0.toByte()});assertTrue(ab.contentEquals(ba))}
            finally{ab.fill(0);ba.fill(0)}
        }catch(e:Exception){throw AssertionError("UNSUPPORTED: API ${Build.VERSION.SDK_INT}, AndroidKeyStore Curve25519 sign/agreement provider ${e.javaClass.simpleName}; no fallback")}
        finally{
            // Names reserved above, only this run; explicit cleanup verification.
            val deleted=aliases.map{alias->runCatching{if(store.containsAlias(alias))store.deleteEntry(alias);!store.containsAlias(alias)}.getOrDefault(false)}
            assertTrue("Test alias cleanup failed",deleted.all{it})
        }
    }
    private fun xPublic(raw:ByteArray):PublicKey=KeyFactory.getInstance("XDH").generatePublic(X509EncodedKeySpec(bytes("302a300506032b656e032100")+raw))
    private fun xPrivate(raw:ByteArray):PrivateKey=KeyFactory.getInstance("XDH").generatePrivate(PKCS8EncodedKeySpec(bytes("302e020100300506032b656e04220420")+raw))
    private fun edPublic(raw:ByteArray):PublicKey=KeyFactory.getInstance("Ed25519").generatePublic(X509EncodedKeySpec(bytes("302a300506032b6570032100")+raw))
    private fun derive(shared:ByteArray,t:ByteArray,label:String):ByteArray{
        val hkdf=HKDFBytesGenerator(SHA256Digest());hkdf.init(HKDFParameters(shared,hash(t),domain+label.toByteArray(Charsets.US_ASCII)))
        return ByteArray(32).also{hkdf.generateBytes(it,0,it.size)}
    }
    @Test fun publicWireVectorsOnActualDeviceProvider(){
        optIn()
        val f=vector();val data=f.getValue("transcript").jsonObject;val t=transcript(data)
        assertEquals(str(f,"transcriptHash"),hex(hash(t)))
        try{
            assertTrue(signedVerify(edPublic(bytes(str(f,"serverSigningPublic"))),"server/1\u0000".toByteArray(Charsets.US_ASCII)+t,bytes(str(f,"serverSignature"))))
            assertTrue(signedVerify(edPublic(bytes(str(f,"clientSigningPublic"))),"client/1\u0000".toByteArray(Charsets.US_ASCII)+t,bytes(str(f,"clientSignature"))))
            // Public known-answer labels only, not a Keystore/device key. This
            // checks wire/provider compatibility separately from opaque keys.
            val label=str(f.getValue("labels").jsonObject,"client");val scalar=hash(label.toByteArray(Charsets.US_ASCII))
            val private=try{xPrivate(scalar)}finally{scalar.fill(0)}
            val shared=agree(private,xPublic(bytes(str(data,"server_eph"))))
            val req=derive(shared,t,"client-to-server");val res=derive(shared,t,"server-to-client");shared.fill(0)
            try{
                assertEquals(str(f,"requestKeyHash"),hex(hash(req)));assertEquals(str(f,"responseKeyHash"),hex(hash(res)))
                assertEquals(f.getValue("requestPlain"),Json.parseToJsonElement(String(SyncKey(req).open(StrictBase64.decode(str(f,"requestPacket"),8192)),Charsets.UTF_8)))
                assertEquals(f.getValue("responsePlain"),Json.parseToJsonElement(String(SyncKey(res).open(StrictBase64.decode(str(f,"responsePacket"),8192)),Charsets.UTF_8)))
                assertEquals(f.getValue("confirmationPlain"),Json.parseToJsonElement(String(SyncKey(res).open(StrictBase64.decode(str(f,"confirmationPacket"),8192)),Charsets.UTF_8)))
            }finally{req.fill(0);res.fill(0)}
        }catch(e:Exception){throw AssertionError("UNSUPPORTED: API ${Build.VERSION.SDK_INT}, actual Ed25519/XDH/AES wire provider ${e.javaClass.simpleName}; no fallback")}
    }
}
