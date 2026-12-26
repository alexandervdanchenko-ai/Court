package ru.danchenko.courtmonitor.core

import java.nio.ByteBuffer
import java.security.MessageDigest
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import org.bouncycastle.crypto.digests.SHA256Digest
import org.bouncycastle.crypto.generators.HKDFBytesGenerator
import org.bouncycastle.crypto.params.HKDFParameters
import org.junit.Assert.*
import org.junit.Test

/** Test-only JVM interop; no Android runtime or actual credentials/transport. */
class CommercialE2EDeltaInteropTest {
    private val now = 1893456000L
    private val a = "https://kad.arbitr.ru/Card/11111111-2222-4333-8444-555555555555"
    private val b = "https://www.vsrf.ru/lk/practice/claims/12345"
    private val domain = "courtmonitor-e2e-delta/1\u0000".toByteArray(Charsets.US_ASCII)
    private val secret = sha("public synthetic E2E delta fixture label".toByteArray())
    private val account = sha("account-fixture".toByteArray())
    private val pc = sha("pc-fixture".toByteArray())
    private val phone = sha("phone-fixture".toByteArray())
    private val pair = ByteArray(16) { 0x11 }
    private val generation = ByteArray(16) { 0x22 }
    private val ctx = account + pc + phone + pair + generation
    private val fixture = javaClass.getResourceAsStream("/commercial_e2e_delta_v1.txt")!!
        .bufferedReader(Charsets.US_ASCII).useLines { lines -> lines.associate { line ->
            val p=line.split('=',limit=2);p[0] to hex(p[1]) } }

    private fun sha(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
    private fun hex(text:String):ByteArray = text.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
    private fun key(context:ByteArray,sender:Int):ByteArray {
        require(sender==1||sender==2)
        val info=domain+(if(sender==1) "pc-to-phone" else "phone-to-pc").toByteArray(Charsets.US_ASCII)
        val generator=HKDFBytesGenerator(SHA256Digest())
        generator.init(HKDFParameters(secret,sha(context),info))
        return ByteArray(32).also { generator.generateBytes(it,0,it.size) }
    }
    private fun header(sender:Int,seq:Int=1):ByteArray = ByteBuffer.allocate(58)
        .put("CMDE1".toByteArray(Charsets.US_ASCII)).put(pair).put(generation).put(sender.toByte())
        .putInt(seq).putLong(now).putLong(now+60).array()
    private fun payload(base:Long,revision:Long,add:String,start:Long,kind:Int):ByteArray {
        val link=add.toByteArray(Charsets.US_ASCII)
        return ByteBuffer.allocate(16+2+2+link.size+2+2+2+link.size+17)
            .putLong(base).putLong(revision).putShort(1).putShort(link.size.toShort()).put(link)
            .putShort(0).putShort(1).putShort(link.size.toShort()).put(link).putLong(start)
            .putLong(now-1).put(kind.toByte()).array()
    }
    private fun encrypt(sender:Int,data:ByteArray,context:ByteArray=ctx,raw:ByteArray=header(sender)):ByteArray {
        // Fixed public test-vector nonce only; runtime Python uses random 96-bit nonce.
        val nonce=ByteArray(12).also { it[11]=1 }
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE,SecretKeySpec(key(context,sender),"AES"),GCMParameterSpec(128,nonce))
        cipher.updateAAD(domain+context+raw)
        return raw+nonce+cipher.doFinal(data)
    }
    private fun decrypt(blob:ByteArray,sender:Int,context:ByteArray=ctx,time:Long=now):ByteArray {
        require(blob.size in 87..65536)
        val raw=blob.copyOfRange(0,58);val h=ByteBuffer.wrap(raw)
        val magic=ByteArray(5).also { h.get(it) };require(String(magic,Charsets.US_ASCII)=="CMDE1")
        require(ByteArray(16).also { h.get(it) }.contentEquals(pair))
        require(ByteArray(16).also { h.get(it) }.contentEquals(generation))
        require(h.get().toInt()==sender && h.int in 1..1_000_000)
        val issued=h.long;val expires=h.long
        require(now-1<=issued && issued<=time && time<expires && expires<=now+600 && expires-issued<=300)
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE,SecretKeySpec(key(context,sender),"AES"),GCMParameterSpec(128,blob.copyOfRange(58,70)))
        cipher.updateAAD(domain+context+raw)
        return cipher.doFinal(blob.copyOfRange(70,blob.size))
    }
    private fun readLink(buf:ByteBuffer):String {
        val n=buf.short.toInt() and 0xffff;require(n in 1..4096 && n<=buf.remaining())
        val raw=ByteArray(n).also { buf.get(it) };require(raw.all { it.toInt() in 0..127 })
        val link=String(raw,Charsets.US_ASCII)
        // Reuse the exact dormant receiver allowlist; never infer public URI.
        require(SharedLinkPageReceiver.canonicalWireLink(link));return link
    }
    private data class Parsed(val base:Long,val revision:Long,val additions:List<String>,val removals:List<String>,val events:List<Triple<String,Long,Int>>)
    private fun parse(data:ByteArray):Parsed {
        val buf=ByteBuffer.wrap(data);val base=buf.long;val revision=buf.long
        require(base>=0 && base<Long.MAX_VALUE-1 && revision==base+1)
        val adds=buf.short.toInt() and 0xffff;require(adds<=128)
        val added=List(adds){readLink(buf)};require(added==added.distinct().sorted())
        val removes=buf.short.toInt() and 0xffff;require(adds+removes<=128)
        val removed=List(removes){readLink(buf)};require(removed==removed.distinct().sorted() && added.none{it in removed})
        val n=buf.short.toInt() and 0xffff;require(n<=128 && adds+removes+n>0)
        val events=List(n){
            val link=readLink(buf);val start=buf.long;val observed=buf.long;val kind=buf.get().toInt()
            require(start in now..(now+366L*86400) && observed in (now-7L*86400)..now && kind in 1..2)
            Triple(link,start,kind)
        }
        require(events==events.distinct().sortedWith(compareBy({it.first},{it.second},{it.third})))
        require(!buf.hasRemaining());return Parsed(base,revision,added,removed,events)
    }
    private fun reject(action:()->Unit){try{action();fail("expected rejection")}catch(_:Exception){}}

    @Test fun pythonPcAndPhoneVectorsRoundTripIndependentJca(){
        val pcBlob=fixture.getValue("pc");val phoneBlob=fixture.getValue("phone")
        val x=payload(0,1,a,now+60,1);val y=payload(1,2,b,now+120,2)
        assertArrayEquals(x,decrypt(pcBlob,1));assertArrayEquals(y,decrypt(phoneBlob,2))
        assertArrayEquals(pcBlob,encrypt(1,x));assertArrayEquals(phoneBlob,encrypt(2,y))
        assertEquals(Parsed(0,1,listOf(a),emptyList(),listOf(Triple(a,now+60,1))),parse(x))
        assertEquals(Parsed(1,2,listOf(b),emptyList(),listOf(Triple(b,now+120,2))),parse(y))
        assertFalse(key(ctx,1).contentEquals(key(ctx,2)))
    }
    @Test fun alteredHeaderDirectionContextTagAndExpiryFailClosed(){
        val blob=fixture.getValue("pc")
        for(i in listOf(0,5,21,37,38,42,50,58,70,blob.lastIndex)){
            val changed=blob.copyOf();changed[i]=(changed[i].toInt() xor 1).toByte();reject{decrypt(changed,1)}
        }
        reject{decrypt(blob,2)};reject{decrypt(blob,1,time=now+60)}
        val wrong=ctx.copyOf();wrong[0]=(wrong[0].toInt() xor 1).toByte();reject{decrypt(blob,1,wrong)}
    }
    @Test fun evenAuthenticatedNoncanonicalOrTrailingPayloadIsRejected(){
        val wrong=payload(0,1,"https://example.invalid/private",now+60,1)
        reject{parse(decrypt(encrypt(1,wrong),1))}
        val badKind=payload(0,1,a,now+60,9);reject{parse(decrypt(encrypt(1,badKind),1))}
        val trailing=payload(0,1,a,now+60,1)+byteArrayOf(0);reject{parse(decrypt(encrypt(1,trailing),1))}
    }
}
