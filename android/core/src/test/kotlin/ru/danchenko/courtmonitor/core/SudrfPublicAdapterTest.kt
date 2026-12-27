package ru.danchenko.courtmonitor.core

import java.net.URI
import java.nio.charset.Charset
import java.time.Instant
import java.time.ZoneId
import org.junit.Assert.*
import org.junit.Test

class SudrfPublicAdapterTest {
    private val url="https://synthetic.mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&srv_num=1&case_id=17&delo_id=1540005&new=0"
    private val uid="50RS0021-01-2026-000001-01"
    private val now=Instant.parse("2026-12-20T08:00:00Z").epochSecond
    private val moscow=ZoneId.of("Europe/Moscow")
    private val c=PersonalReaderCase("2-17/2026","Условный городской суд","Первая инстанция","2026-12-22 13:15",
        caseRef="a".repeat(64),publicUrl=url,uid=uid)
    private fun movement(date:String="22.12.2026",time:String="13:15",result:String="")="""
      <table><tr><th colspan="8">Движение дела</th></tr>
      <tr><th>Наименование события</th><th>Дата события</th><th>Время</th><th>Место проведения</th>
      <th>Результат события</th><th>Основание</th><th>Примечание</th><th>Дата размещения</th></tr>
      <tr><td>Судебное заседание</td><td>$date</td><td>$time</td><td>зал 101</td><td>$result</td><td></td><td></td><td>01.12.2026</td></tr></table>"""
    private fun info(u:String)="""<table><tr><td>Уникальный идентификатор дела</td><td>$u</td></tr>
      <tr><td>Состояние дела</td><td>В производстве</td></tr></table>"""
    private fun classic(number:String="2-17/2026",u:String=uid,body:String=movement(),extra:String="")="""
      <html><head><meta charset="windows-1251"><title>Условный городской суд</title></head>
      <body>$extra<div class="heading_title">Условный городской суд</div><div id="content">
      <div class="title">Гражданские дела — первая инстанция</div><div class="casenumber">ДЕЛО № $number</div>
      <ul><li id="tab1">ДЕЛО</li><li id="tab2">ДВИЖЕНИЕ ДЕЛА</li></ul>
      <div id="cont1">I</div><div id="cont2">$body</div></div></body></html>""".replace("<div id=\"cont1\">I</div>","<div id=\"cont1\">"+info(u)+"</div>")
    private fun modern(body:String=movement(time=""))="""
      <html><head><meta charset="utf-8"><title>Условный городской суд</title></head>
      <body><div class="heading_title">Условный городской суд</div><div class="name-instanse">Гражданские дела — первая инстанция</div>
      <div id="case_window"><div class="case-num">ДЕЛО № 2-17/2026</div>
      <ul><li id="tab_id_Case">ДЕЛО</li><li id="tab_id_EventList">ДВИЖЕНИЕ ДЕЛА</li></ul>
      <div id="tab_content_Case">INFO</div>
      <div id="tab_content_EventList">$body<div class="mobile-lawcase">$body</div></div></div></body></html>""".replace("INFO",info(uid))
    private fun transport(html:String,status:Int=200,final:URI=URI(url),encoding:String="windows-1251")=
        PublicCourtTransport { PublicCourtResponse(status,final,"text/html; charset="+encoding,html.toByteArray(Charset.forName(encoding))) }
    @Test fun classicCp1251AndV4DateOnly() {
        val first=SudrfPublicAdapter.check(c,moscow,transport(classic()),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,first.status)
        assertEquals(uid,first.observation!!.uid)
        assertEquals("2026-12-22 13:15",first.observation!!.nextHearing)
        assertEquals(PublicCourtStatus.UNCHANGED,SudrfPublicAdapter.check(c,moscow,transport(classic()),first.observation,now+1).status)
        val modernCase=c.copy(nextHearing="")
        val v=SudrfPublicAdapter.check(modernCase,moscow,transport(modern(),encoding="UTF-8"),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,v.status)
        assertEquals("2026-12-22",v.observation!!.nextHearing)
        assertNull(v.observation!!.events.single().time) // no fabricated midnight
    }
    @Test fun wrongIdentityCaptchaPartialAndRedirectPreservePrevious() {
        val o=SudrfPublicAdapter.check(c,moscow,transport(classic()),now=now).observation!!
        val bad=listOf(
            transport(classic(number="2-18/2026")) to PublicCourtStatus.IDENTITY_MISMATCH,
            transport(classic(u="50RS0022-01-2026-000001-01")) to PublicCourtStatus.IDENTITY_MISMATCH,
            transport(classic(extra="<input name='captcha'>")) to PublicCourtStatus.MANUAL_REQUIRED,
            transport(classic(body="")) to PublicCourtStatus.PARTIAL,
            transport(classic(),final=URI(url.replace("case_id=17","case_id=18"))) to PublicCourtStatus.IDENTITY_MISMATCH,
            transport("",status=429) to PublicCourtStatus.MANUAL_REQUIRED
        )
        for((t,s) in bad) {
            val r=SudrfPublicAdapter.check(c,moscow,t,o,now+1)
            assertEquals(s,r.status);assertEquals(o,r.observation);assertFalse(r.changed)
        }
    }
    @Test fun zoneMustBeExplicitAndDifferentZonesAffectSameLocalClock() {
        var calls=0
        val never=PublicCourtTransport{calls++;throw AssertionError("Unexpected network")}
        assertEquals(PublicCourtStatus.UNSUPPORTED,SudrfPublicAdapter.check(c,null,never,now=now).status)
        assertEquals(0,calls)
        val row=classic(body=movement(date="20.12.2026",time="13:15"))
        val rowCase=c.copy(nextHearing="")
        val inMoscow=SudrfPublicAdapter.check(rowCase,moscow,transport(row),now=now)
        assertEquals("2026-12-20 13:15",inMoscow.observation!!.nextHearing)
        val inKhabarovsk=SudrfPublicAdapter.check(rowCase,ZoneId.of("Asia/Vladivostok"),transport(row),now=now)
        assertNull(inKhabarovsk.observation!!.nextHearing)
    }
    @Test fun sharedDispatcherKnownZoneAndNoUnknownCourtFetch() {
        assertTrue(PublicCourtMonitor.support(c))
        val checked=PublicCourtMonitor.check(c,transport=transport(classic()),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,checked.status)
        // The user-approved locator UID remains unchanged if the PC did not
        // supply one; the shared encrypted store binds the explicit selection.
        val without=c.copy(uid=null)
        val missing=PublicCourtMonitor.check(without,transport=transport(classic()),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,missing.status)
        assertNull(missing.observation!!.uid)
        val unknown=c.copy(publicUrl=url.replace("synthetic.mo.sudrf.ru","synthetic.unknown.sudrf.ru"))
        assertFalse(PublicCourtMonitor.support(unknown))
        var requests=0
        val none=PublicCourtTransport{requests++;throw AssertionError("Unexpected court request")}
        val res=PublicCourtMonitor.check(unknown,transport=none,now=now)
        assertEquals(PublicCourtStatus.UNSUPPORTED,res.status)
        assertEquals(0,requests)
        assertEquals(ZoneId.of("Europe/Moscow"),SudrfPublicAdapter.verifiedCourtZone(c.copy(publicUrl=url.replace("synthetic.mo.sudrf.ru","2kas.sudrf.ru"))))
        assertEquals(ZoneId.of("Europe/Moscow"),SudrfPublicAdapter.verifiedCourtZone(c.copy(publicUrl=url.replace("synthetic.mo.sudrf.ru","synthetic--mo.sudrf.ru"))))
    }
    @Test fun existingPublicCardAllowlistRemainsSeparatedByAdapter() {
        val uuid="10000000-0000-4000-8000-000000000001"
        val kad="https://kad.arbitr.ru/Card/"+uuid
        val vs="https://www.vsrf.ru/lk/practice/claims/12345"
        val mos="https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/"+uuid
        for(valid in listOf(kad,vs,mos)){
            assertEquals(valid,PublicMonitorLink.safeUrl(valid))
            assertNull(SudrfPublicAdapter.canonicalUrl(valid))
        }
        // KS applicant-name search, private MGS cabinet and non-card KAD paths remain denied.
        for(invalid in listOf("https://www.ksrf.ru/Petition/CurrentStatus.php?fio=PRIVATE",
            "https://www.mos-gorsud.ru/lk/services/cases/civil/details/"+uuid,
            "https://kad.arbitr.ru/","https://www.vsrf.ru/lk/practice/claims?keywords=PRIVATE"))
            assertNull(PublicMonitorLink.safeUrl(invalid))
    }
    @Test fun exactPublicLocatorAndKnownKartoteka() {
        assertNotNull(SudrfPublicAdapter.canonicalUrl(url))
        for(newId in listOf("5","2800001","2450001"))
            assertNotNull(SudrfPublicAdapter.canonicalUrl(url.replace("new=0","new="+newId)))
        for(bad in listOf(
            url.replace("https:","http:"),url.replace("synthetic.mo.sudrf.ru","ej.sudrf.ru"),
            url.replace("synthetic.mo.sudrf.ru","synthetic.mo.sudrf.ru.evil.invalid"),
            url+"&case_id=18",url+"&captchaid=secret",url+"&case_uid=not-a-locator",
            url.replace("name_op=case","name_op=r"),url+"&x=%2f",url+"#x",url+"&_hideJudge=2",url+"&_new=5",url.replace("new=0","new=-1"),url.replace("synthetic.mo.sudrf.ru","private.ej.sudrf.ru")
        )){assertNull(SudrfPublicAdapter.canonicalUrl(bad));assertNull(PublicMonitorLink.safeUrl(bad))}
        val upper=url.replace("https://synthetic.mo.sudrf.ru","HTTPS://SYNTHETIC.MO.SUDRF.RU")
        assertEquals(url,PublicMonitorLink.safeUrl(upper))
        assertEquals(url,SudrfPublicAdapter.canonicalUrl(upper).toString())
    }
    @Test fun urlOnlyIdentityFromClassicAndModernFixturesWithExplicitConfirmation(){
        fun identity(result:PublicCaseIdentityDiscovery)=(result as PublicCaseIdentityDiscovery.Candidate).identity
        val found=identity(PublicCourtMonitor.discoverIdentity(url,transport(classic(body="")),now))
        assertEquals(url,found.canonicalUrl);assertEquals("2-17/2026",found.number)
        assertEquals("Условный городской суд",found.court);assertEquals("Первая инстанция",found.instance)
        assertEquals(uid,found.uid);assertEquals(now,found.checkedAt)
        val modern=identity(PublicCourtMonitor.discoverIdentity(url,transport(modern(body=""),encoding="UTF-8"),now))
        assertEquals(found.number,modern.number);assertEquals(found.court,modern.court);assertEquals(found.uid,modern.uid)
        val blank=LocalCaseRegistry.create().addManual(LocalCaseFields(publicUrl=url),now=now)
        val row=blank.active().single();assertNull(blank.monitorCandidate(row.id))
        assertThrows(IllegalArgumentException::class.java){blank.confirmDiscoveredIdentity(row.id,row.revision,found,false,now)}
        val filled=blank.confirmDiscoveredIdentity(row.id,row.revision,found,true,now+1)
        assertEquals(row.id,filled.active().single().id);assertEquals(now,filled.active().single().publicIdentityCheckedAt)
        assertTrue(PublicCourtMonitor.support(filled.monitorCandidate(row.id)!!))
        // Identity-only preview is not a verified hearing when movement is missing.
        assertEquals(PublicCourtStatus.PARTIAL,PublicCourtMonitor.check(filled.monitorCandidate(row.id)!!,transport=transport(classic(body="")),now=now).status)
    }
    @Test fun identityPreviewNeverGuessesCourtNumberInstanceOrUid(){
        val header="<div class=\"heading_title\">Условный городской суд</div>"
        val cardNum="<div class=\"casenumber\">ДЕЛО № 2-17/2026</div>"
        val cases=listOf(
            classic().replace(header,""), // generic title alone isn't source court proof
            classic().replace(header,header+"<div class='heading_title'>Иной районный суд</div>"),
            classic().replace(cardNum,cardNum+"<div class='casenumber'>ДЕЛО № 2-18/2026</div>"),
            classic().replace("Гражданские дела — первая инстанция","Материал"),
            classic().replace("Гражданские дела — первая инстанция","Апелляция и кассация"),
            classic(number="не номер"),classic(u="не УИД"),
            classic(extra="<input name='captcha'>")
        )
        for(html in cases)assertTrue(PublicCourtMonitor.discoverIdentity(url,transport(html),now) is PublicCaseIdentityDiscovery.Failed)
        val captcha=PublicCourtMonitor.discoverIdentity(url,transport(classic(extra="<input name='captcha'>")),now)
        assertEquals(PublicCourtStatus.MANUAL_REQUIRED,(captcha as PublicCaseIdentityDiscovery.Failed).reason)
    }
    @Test fun judicialUidMustMatchExactLocatorAndUuidIsNotInventedUid(){
        val locator=url.replace("case_id=17","case_uid=$uid")
        val canon=PublicCourtMonitor.discoverIdentity(locator,transport(classic(u=uid.replace("RS","РС")),final=URI(locator)),now)
        assertEquals(uid,(canon as PublicCaseIdentityDiscovery.Candidate).identity.uid)
        val bad=PublicCourtMonitor.discoverIdentity(locator,transport(classic(u="50RS0022-01-2026-000001-01"),final=URI(locator)),now)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,(bad as PublicCaseIdentityDiscovery.Failed).reason)
        val absent=PublicCourtMonitor.discoverIdentity(locator,transport(classic(u=""),final=URI(locator)),now)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,(absent as PublicCaseIdentityDiscovery.Failed).reason)
        val uuidLocator=url.replace("case_id=17","case_uid=10000000-0000-4000-8000-000000000001")
        val uuid=PublicCourtMonitor.discoverIdentity(uuidLocator,transport(classic(u=""),final=URI(uuidLocator)),now)
        assertNull((uuid as PublicCaseIdentityDiscovery.Candidate).identity.uid)
    }
    @Test fun identityPreviewDoesNotExpandUnsafeLocatorOrUnknownZoneMonitoring(){
        var calls=0
        val never=PublicCourtTransport{calls++;throw AssertionError("Unexpected network")}
        for(bad in listOf(url.replace("synthetic.mo.sudrf.ru","ej.sudrf.ru"),url+"&token=PRIVATE",url+"&case_id=18",url+"#x"))
            assertTrue(PublicCourtMonitor.discoverIdentity(bad,never,now) is PublicCaseIdentityDiscovery.Failed)
        assertEquals(0,calls)
        val redirect=PublicCourtMonitor.discoverIdentity(url,transport("",302),now)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,(redirect as PublicCaseIdentityDiscovery.Failed).reason)
        val wrong=PublicCourtMonitor.discoverIdentity(url,transport(classic(),final=URI(url.replace("case_id=17","case_id=18"))),now)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,(wrong as PublicCaseIdentityDiscovery.Failed).reason)
        val unknown=url.replace("synthetic.mo.sudrf.ru","synthetic.unknown.sudrf.ru")
        val preview=PublicCourtMonitor.discoverIdentity(unknown,transport(classic(),final=URI(unknown)),now)
        val found=(preview as PublicCaseIdentityDiscovery.Candidate).identity
        val blank=LocalCaseRegistry.create().addManual(LocalCaseFields(publicUrl=unknown),now=now)
        val row=blank.active().single()
        val filled=blank.confirmDiscoveredIdentity(row.id,row.revision,found,true,now+1)
        assertFalse(PublicCourtMonitor.support(filled.monitorCandidate(row.id)!!))
        assertEquals(PublicCourtStatus.UNSUPPORTED,PublicCourtMonitor.check(filled.monitorCandidate(row.id)!!,transport=never,now=now).status)
        assertEquals(0,calls)
    }
    @Test fun identityPreviewRejectsConflictingEncodingAndBlockedResponse(){
        val mismatch=PublicCourtMonitor.discoverIdentity(url,transport(classic(),encoding="UTF-8"),now)
        assertEquals(PublicCourtStatus.PARTIAL,(mismatch as PublicCaseIdentityDiscovery.Failed).reason)
        for(code in listOf(401,403,429)){
            val blocked=PublicCourtMonitor.discoverIdentity(url,transport("",status=code),now)
            assertEquals(PublicCourtStatus.MANUAL_REQUIRED,(blocked as PublicCaseIdentityDiscovery.Failed).reason)
        }
    }

    @Test fun dualOfficialLocatorAndEscapedManualPastePreserveExactIdentity() {
        val opaque="aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        val dual=url.replace("delo_id=1540005&new=0","case_uid=$opaque&delo_id=5&new=5")
        for(host in listOf("synthetic.mo.sudrf.ru","synthetic--twr.sudrf.ru","synthetic.spb.sudrf.ru")){
            val link=dual.replace("synthetic.mo.sudrf.ru",host)
            assertEquals(link,PublicMonitorLink.safeUrl(link))
            assertEquals(link,PublicMonitorLink.fromUserInput(link.replace("&","&amp;")))
            assertEquals(link,PublicMonitorLink.fromUserInput(link.replace("&","\\&amp;")))
            assertNull(PublicMonitorLink.fromUserInput(link.replace("&","\\&")))
            assertNull(PublicMonitorLink.fromUserInput(link.replace("&","&amp;amp;")))
            // Shared sync and transport continue to accept canonical URLs only.
            assertNull(PublicMonitorLink.safeUrl(link.replace("&","&amp;")))
            assertEquals(URI(link),SudrfPublicAdapter.canonicalUrl(link))
            for(bad in listOf(link+"&case_id=18",link+"&case_uid=$opaque",link+"&_uid=$opaque",
                    link.replace("case_uid=","_uid="),link+"&new=6",
                    link.replace(host,host+".invalid"),link.replace(host,"private.ej.sudrf.ru"))){
                assertNull(PublicMonitorLink.safeUrl(bad))
                assertNull(SudrfPublicAdapter.canonicalUrl(bad))
            }
        }
        val paired=c.copy(publicUrl=dual)
        var calls=0
        val good=PublicCourtTransport { actual ->
            calls++;assertEquals(URI(dual),actual)
            PublicCourtResponse(200,actual,"text/html; charset=windows-1251",classic().toByteArray(Charset.forName("windows-1251")))
        }
        val observed=SudrfPublicAdapter.check(paired,moscow,good,now=now)
        assertEquals(PublicCourtStatus.VERIFIED,observed.status)
        assertEquals(dual,observed.observation!!.publicUrl)
        assertEquals(1,calls)
        for(other in listOf(dual.replace("case_id=17","case_id=18"),dual.replace(opaque,"ffffffff-bbbb-4ccc-8ddd-eeeeeeeeeeee"),
                dual.replace("&case_uid=$opaque",""),dual.replace("new=5","new=6"))){
            val changed=SudrfPublicAdapter.check(paired,moscow,transport(classic(),final=URI(other)),observed.observation,now+1)
            assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,changed.status)
            assertEquals(observed.observation,changed.observation)
        }
    }

    @Test fun dualJudicialUidMustStillMatchTheCard() {
        val dual=url+"&case_uid=$uid"
        val paired=c.copy(publicUrl=dual,uid=null)
        val good=SudrfPublicAdapter.check(paired,moscow,transport(classic(),final=URI(dual)),now=now)
        assertEquals(PublicCourtStatus.VERIFIED,good.status)
        val bad=SudrfPublicAdapter.check(paired,moscow,transport(classic(u="50RS0022-01-2026-000001-01"),final=URI(dual)),good.observation,now+1)
        assertEquals(PublicCourtStatus.IDENTITY_MISMATCH,bad.status)
        assertEquals(good.observation,bad.observation)
    }

}
