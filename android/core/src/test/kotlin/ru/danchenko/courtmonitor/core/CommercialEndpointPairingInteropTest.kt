package ru.danchenko.courtmonitor.core

import java.nio.ByteBuffer
import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import org.bouncycastle.crypto.digests.SHA256Digest
import org.bouncycastle.crypto.generators.HKDFBytesGenerator
import org.bouncycastle.crypto.params.HKDFParameters
import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.params.X25519PrivateKeyParameters
import org.bouncycastle.crypto.params.X25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import org.junit.Assert.*
import org.junit.Test

/** Test-only JVM provider interoperability, not Android device key enrollment. */
class CommercialEndpointPairingInteropTest {
    private val now=1893456000L
    private val domain="courtmonitor-e2e-pair/1\u0000".toByteArray(Charsets.US_ASCII)
    private val deltaDomain="courtmonitor-e2e-delta/1\u0000".toByteArray(Charsets.US_ASCII)
    private val account=sha("account-fixture".toByteArray())
    private val pc=sha("pc-fixture".toByteArray())
    private val phone=sha("phone-fixture".toByteArray())
    private val issuer=ed("public synthetic pairing issuer label").generatePublicKey().encoded
    private val pcEd=ed("public synthetic pairing pc identity label").generatePublicKey().encoded
    private val phoneEd=ed("public synthetic pairing phone identity label").generatePublicKey().encoded
    private val pcX=X25519PrivateKeyParameters(sha("public synthetic pairing pc X25519 label".toByteArray()),0)
    private val phoneX=X25519PrivateKeyParameters(sha("public synthetic pairing phone X25519 label".toByteArray()),0)
    private val fixture=javaClass.getResourceAsStream("/commercial_endpoint_pairing_v1.txt")!!
        .bufferedReader(Charsets.US_ASCII).useLines{lines->lines.associate{line->val s=line.split('=',limit=2);s[0] to hex(s[1])}}
    private fun sha(bytes:ByteArray)=MessageDigest.getInstance("SHA-256").digest(bytes)
    private fun hex(text:String)=text.chunked(2).map{it.toInt(16).toByte()}.toByteArray()
    private fun ed(label:String)=Ed25519PrivateKeyParameters(sha(label.toByteArray()),0)
    private fun take(buf:ByteBuffer,n:Int)=ByteArray(n).also{buf.get(it)}
    private fun label(x:String)=x.toByteArray(Charsets.US_ASCII)
    private fun verify(public:ByteArray,context:String,body:ByteArray,sig:ByteArray){
        val verifier=Ed25519Signer();verifier.init(false,Ed25519PublicKeyParameters(public,0))
        val message=domain+label(context)+body;verifier.update(message,0,message.size)
        require(verifier.verifySignature(sig))
    }
    private fun hkdf(secret:ByteArray,salt:ByteArray,info:ByteArray):ByteArray{
        val k=HKDFBytesGenerator(SHA256Digest());k.init(HKDFParameters(secret,salt,info));return ByteArray(32).also{k.generateBytes(it,0,32)}
    }
    private fun mac(key:ByteArray,body:ByteArray):ByteArray{
        val m=Mac.getInstance("HmacSHA256");m.init(SecretKeySpec(key,"HmacSHA256"));return m.doFinal(body)
    }
    private fun cert(raw:ByteArray,role:Int,time:Long=now,expectedAccount:ByteArray=account):ByteArray{
        require(raw.size==198);val buf=ByteBuffer.wrap(raw,0,134)
        require(take(buf,5).contentEquals(label("CMDC1")) && take(buf,32).contentEquals(expectedAccount) && buf.get().toInt()==role)
        require(take(buf,32).contentEquals(if(role==1)pc else phone));val public=take(buf,32);take(buf,16)
        val issued=buf.long;val expires=buf.long;require(issued<=time&&time<expires&&expires-issued<=900)
        verify(issuer,"data-device-certificate\u0000",raw.copyOfRange(0,134),raw.copyOfRange(134,198));return public
    }
    private data class Offer(val pair:ByteArray,val generation:ByteArray,val public:ByteArray,val cert:ByteArray)
    private fun offer(raw:ByteArray,time:Long=now):Offer{
        require(raw.size==355);val b=ByteBuffer.wrap(raw)
        require(take(b,5).contentEquals(label("CMPO1")));val pair=take(b,16);val gen=take(b,16);val public=take(b,32)
        val issued=b.long;val expires=b.long;val grant=b.long;require(issued<=time&&time<expires&&expires-issued<=300&&grant in expires..issued+900)
        val own=cert(take(b,198),1,time);verify(own,"pc-offer\u0000",raw.copyOfRange(0,291),take(b,64))
        return Offer(pair,gen,public,own)
    }
    private fun response(raw:ByteArray,offer:ByteArray):Pair<ByteArray,ByteArray>{
        require(raw.size==331);val b=ByteBuffer.wrap(raw)
        require(take(b,5).contentEquals(label("CMPR1")) && take(b,32).contentEquals(sha(offer)))
        val public=take(b,32);val own=cert(take(b,198),2);verify(own,"phone-response\u0000",raw.copyOfRange(0,267),take(b,64))
        return public to own
    }
    private fun master(private:X25519PrivateKeyParameters,peer:ByteArray,full:ByteArray):ByteArray{
        val shared=ByteArray(32);private.generateSecret(X25519PublicKeyParameters(peer,0),shared,0)
        return hkdf(shared,full,domain+label("endpoint-master\u0000"))
    }
    private fun proof(public:ByteArray,context:String,full:ByteArray,prior:ByteArray,master:ByteArray,raw:ByteArray){
        require(raw.size==96);val sig=raw.copyOfRange(0,64);val body=full+prior
        verify(public,context,body,sig)
        val key=hkdf(master,full,domain+label("key-confirmation\u0000"))
        require(MessageDigest.isEqual(mac(key,domain+label(context)+body+sig),raw.copyOfRange(64,96)))
    }
    private fun reject(action:()->Unit){try{action();fail("expected denial")}catch(_:Exception){}}

    @Test fun independentlyVerifyBothCertifiedKeysTranscriptAndDirectionalMaster(){
        val o=fixture.getValue("offer");val r=fixture.getValue("response");val parsed=offer(o);val (peer,identity)=response(r,o)
        assertArrayEquals(pcEd,parsed.cert);assertArrayEquals(phoneEd,identity)
        assertArrayEquals(pcX.generatePublicKey().encoded,parsed.public);assertArrayEquals(phoneX.generatePublicKey().encoded,peer)
        val full=sha(domain+label("full-transcript\u0000")+o+r);assertArrayEquals(fixture.getValue("fingerprint"),full)
        val master=master(pcX,peer,full);assertArrayEquals(master,master(phoneX,parsed.public,full));assertArrayEquals(fixture.getValue("master_hash"),sha(master))
        val first=fixture.getValue("pc_proof");val second=fixture.getValue("phone_proof");val ack=fixture.getValue("ack")
        proof(parsed.cert,"pc-consent\u0000",full,byteArrayOf(),master,first)
        proof(identity,"phone-consent\u0000",full,first,master,second)
        proof(parsed.cert,"pc-ack\u0000",full,first+second,master,ack)
        val ctx=account+pc+phone+parsed.pair+parsed.generation
        assertArrayEquals(fixture.getValue("pc_key_hash"),sha(hkdf(master,sha(ctx),deltaDomain+label("pc-to-phone"))))
        assertArrayEquals(fixture.getValue("phone_key_hash"),sha(hkdf(master,sha(ctx),deltaDomain+label("phone-to-pc"))))
    }
    @Test fun substitutedCertificateOfferResponseAndExpiredOfferReject(){
        val o=fixture.getValue("offer");val r=fixture.getValue("response")
        for(i in listOf(0,5,21,37,69,77,85,93,150,354)){
            val bad=o.copyOf();bad[i]=(bad[i].toInt() xor 1).toByte();reject{offer(bad)}
        }
        for(i in listOf(0,5,37,69,150,330)){
            val bad=r.copyOf();bad[i]=(bad[i].toInt() xor 1).toByte();reject{response(bad,o)}
        }
        reject{offer(o,now+300)};reject{cert(o.copyOfRange(93,291),2)}
        reject{cert(o.copyOfRange(93,291),1,expectedAccount=ByteArray(32))}
    }
    @Test fun signatureAndSecretConfirmationBothRequired(){
        val o=fixture.getValue("offer");val r=fixture.getValue("response");val parsed=offer(o);val(peer,_)=response(r,o)
        val full=sha(domain+label("full-transcript\u0000")+o+r);val master=master(pcX,peer,full);val pcProof=fixture.getValue("pc_proof")
        for(i in listOf(0,63,64,95)){
            val bad=pcProof.copyOf();bad[i]=(bad[i].toInt() xor 1).toByte();reject{proof(pcEd,"pc-consent\u0000",full,byteArrayOf(),master,bad)}
        }
        reject{proof(pcEd,"pc-consent\u0000",full,byteArrayOf(),ByteArray(32),pcProof)}
        reject{proof(phoneEd,"phone-consent\u0000",full,byteArrayOf(),master,pcProof)}
    }
}
