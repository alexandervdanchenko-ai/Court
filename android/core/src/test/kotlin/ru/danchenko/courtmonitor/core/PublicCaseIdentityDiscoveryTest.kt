package ru.danchenko.courtmonitor.core

import java.net.URI
import java.time.Instant
import org.junit.Assert.*
import org.junit.Test

class PublicCaseIdentityDiscoveryTest {
    private val url="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-4000-8000-000000000001"
    private val number="33-999999/2099"
    private val uid="77RS9999-01-2099-999999-01"
    private val court="Синтетический городской суд"
    private val now=Instant.parse("2026-12-24T00:00:00Z").epochSecond
    private fun row(label:String,value:String)="""<div class="row"><div class="left">$label</div><div class="right">$value</div></div>"""
    private fun body(n:String=number,u:String?=uid,courts:String="<li>$court</li>",extra:String="",challenge:String="")=
        """<html><body>$challenge<ul class="breadcrumb">$courts</ul><div class="card-sud">
           ${row("Номер дела",n)}${u?.let{row("Уникальный идентификатор дела",it)}.orEmpty()}$extra
        </div></body></html>"""
    private fun response(html:String,status:Int=200,final:URI=URI(url),location:String?=null,content:String?="text/html")=
        PublicCourtResponse(status,final,content,html.toByteArray(Charsets.UTF_8),location)
    private fun discover(html:String)=PublicCourtMonitor.discoverIdentity(url,PublicCourtTransport{response(html)},now)
    private fun identity(result:PublicCaseIdentityDiscovery)=
        (result as PublicCaseIdentityDiscovery.Candidate).identity
    private fun failed(result:PublicCaseIdentityDiscovery,reason:PublicCourtStatus?=null){
        assertTrue(result is PublicCaseIdentityDiscovery.Failed)
        if(reason!=null)assertEquals(reason,(result as PublicCaseIdentityDiscovery.Failed).reason)
    }
    @Test fun exactPublicLocatorProducesIdentityOnlyWithoutHearingTable(){
        val got=identity(discover(body()))
        assertEquals(url,got.canonicalUrl);assertEquals(number,got.number);assertEquals(court,got.court)
        assertEquals("Апелляция",got.instance);assertEquals(uid,got.uid);assertEquals(now,got.checkedAt)
        assertFalse(got.toString().contains(number));assertFalse(got.toString().contains(uid))
        assertNull(identity(discover(body(u=null))).uid)
        val ordinary=PublicCourtMonitor.check(PersonalReaderCase(number,court,"Апелляция","",caseRef="a".repeat(64),publicUrl=url,uid=uid),
            transport=PublicCourtTransport{response(body())},now=now)
        assertEquals(PublicCourtStatus.PARTIAL,ordinary.status);assertNull(ordinary.observation)
    }
    @Test fun manualPreviewNeverContactsUnknownOrCredentialedUrl(){
        var calls=0
        val fake=PublicCourtTransport{calls++;response(body())}
        for(raw in listOf("https://evil.invalid/",url+"?participant=SYN_PRIVATE",url+"#x","http://"+url.substringAfter("https://"),
            url.replace("https://","https://user@"),"https://kad.arbitr.ru/Card/00000000-0000-4000-8000-000000000001",
            "https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil"))failed(PublicCourtMonitor.discoverIdentity(raw,fake,now),PublicCourtStatus.UNSUPPORTED)
        failed(PublicCourtMonitor.discoverIdentity(url,fake,0),PublicCourtStatus.PARTIAL)
        assertEquals(0,calls)
    }
    @Test fun ambiguityMissingIdentityAndInvalidPublicUidFailClosed(){
        for(h in listOf(body(n=""),body(n="not a number"),body(u="invalid"),body(courts="<li>Судья</li>"),
            body(courts="<li>$court</li><li>Иной районный суд</li>"),body(extra=row("Номер жалобы","33-999998/2099")),
            body(extra=row("Номер дела","33-999998/2099")),body(extra=row("Номер жалобы","не номер")),
            body(extra="</div><div class='card-sud'>"),body(courts="<li>Судьягородской</li>")))failed(discover(h))
        val ok=identity(discover(body(extra=row("Номер связанного дела","11-1/2099")+row("Номер дела первой инстанции","11-2/2099"))))
        assertEquals(number,ok.number)
    }
    @Test fun challengeOverridesStaleValidCardAndBlockedStatus(){
        failed(discover(body(challenge="<div>Я не робот</div>")),PublicCourtStatus.MANUAL_REQUIRED)
        failed(discover(body(challenge="<iframe title='SmartCaptcha'></iframe>")),PublicCourtStatus.MANUAL_REQUIRED)
        for(code in listOf(401,403,429))failed(PublicCourtMonitor.discoverIdentity(url,PublicCourtTransport{response(body(),code)},now),PublicCourtStatus.MANUAL_REQUIRED)
        failed(PublicCourtMonitor.discoverIdentity(url,PublicCourtTransport{response(body(),503)},now),PublicCourtStatus.UNAVAILABLE)
    }
    @Test fun oneIdenticalPathAliasOnlyAndNoUnverifiedFinalUrl(){
        val alias=URI(url.replace("www.",""))
        var calls=0
        val ok=PublicCourtTransport{u->calls++;if(u==URI(url))response("",302,u,alias.toString()) else response(body(),final=u)}
        assertEquals(url,identity(PublicCourtMonitor.discoverIdentity(url,ok,now)).canonicalUrl);assertEquals(2,calls)
        calls=0
        val second=PublicCourtTransport{u->calls++;response("",302,u,if(u==URI(url))alias.toString() else url)}
        failed(PublicCourtMonitor.discoverIdentity(url,second,now),PublicCourtStatus.IDENTITY_MISMATCH);assertEquals(2,calls)
        calls=0
        val wrong=PublicCourtTransport{u->calls++;response("",302,u,url.replace("000000000001","000000000002"))}
        failed(PublicCourtMonitor.discoverIdentity(url,wrong,now),PublicCourtStatus.IDENTITY_MISMATCH);assertEquals(1,calls)
        failed(PublicCourtMonitor.discoverIdentity(url,PublicCourtTransport{response(body(),final=alias)},now),PublicCourtStatus.IDENTITY_MISMATCH)
    }
    @Test fun boundedBodyTypeAndMalformedUtf8FailClosed(){
        val bad=listOf(response("",content="text/html"),response(body(),content="application/json"),
            PublicCourtResponse(200,URI(url),"text/html",ByteArray(PublicCourtMonitor.MAX_HTML+1)),
            PublicCourtResponse(200,URI(url),"text/html",byteArrayOf(0xc3.toByte(),0x28)))
        bad.forEach{r->failed(PublicCourtMonitor.discoverIdentity(url,PublicCourtTransport{r},now))}
    }
}
