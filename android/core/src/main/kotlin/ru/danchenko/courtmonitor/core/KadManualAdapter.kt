package ru.danchenko.courtmonitor.core

import java.net.URI
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.util.Locale
import org.jsoup.Jsoup
import org.jsoup.nodes.Element

/** A user-visible summary of one captured public KAD card. It is not a monitoring observation.
 * A local clock from a court header has no independently verified court timezone. */
data class KadManualHearing(val date:String,val localTime:String?,val place:String) {
    override fun toString()="KadManualHearing(redacted)"
}
data class KadManualProduction(val instance:String,val court:String,val registrationDate:String?,val result:String,
                               val announcedHearing:KadManualHearing?) {
    override fun toString()="KadManualProduction(redacted)"
}
data class KadManualPreview(val number:String,val productions:List<KadManualProduction>,val visibleChronologyRows:Int) {
    override fun toString()="KadManualPreview(redacted)"
}
data class KadManualResult(val status:PublicCourtStatus,val preview:KadManualPreview?=null)

/**
 * The desktop KAD adapter requires a visible, manually verified browser and JS-expanded chronology.
 * Android autonomous monitoring must not request KAD directly. This parser accepts only a bounded
 * in-memory DOM capture from an explicitly user-confirmed official main-frame URL. A future native
 * wrapper must authenticate that capture provenance; a file name or caller-supplied arbitrary URL
 * is not a browser-origin proof. No JS, network, cookies, credentials, private cabinet or persistence.
 *
 * Even a valid capture is PARTIAL: header announcements are not the complete chronology and never
 * erase the last good record, mark monitoring verified, or generate calendar events.
 */
object KadManualAdapter {
    private val pattern=Regex("[АA]([0-9]{1,3})-([0-9]{1,12})/([0-9]{4})",RegexOption.IGNORE_CASE)
    private val isoDate=DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT).withResolverStyle(ResolverStyle.STRICT)
    private val datePattern=Regex("[0-9]{2}\\.[0-9]{2}\\.[0-9]{4}")
    private val hearingPattern=Regex("^Следующее заседание:\\s*([0-9]{2}\\.[0-9]{2}\\.[0-9]{4})(?:\\s*,\\s*([0-9]{1,2}:[0-9]{2}))?\\s*(?:,\\s*(.{0,160}))?$",RegexOption.IGNORE_CASE)
    private val challengeSelectors=".b-pravocaptcha-modal_wrapper,#captcha,.b-checking"
    private val errorText=Regex("502 bad gateway|503 service unavailable|504 gateway timeout|internal server error|ошибка соединения|сайт временно недоступен",RegexOption.IGNORE_CASE)
    private class Failed(val status:PublicCourtStatus):Exception()
    private fun fail(s:PublicCourtStatus):Nothing=throw Failed(s)
    private fun partial():Nothing=fail(PublicCourtStatus.PARTIAL)
    private fun norm(s:String)=s.trim().replace(Regex("[\\s\\u00a0]+")," ")
    private fun number(s:String):String?=pattern.matchEntire(norm(s).replace(" ",""))?.let{
        "А"+it.groupValues[1]+"-"+it.groupValues[2]+"/"+it.groupValues[3]
    }
    private fun text(e:Element?)=norm(e?.text().orEmpty())
    private fun day(s:String):String=try {
        LocalDate.parse(s,isoDate).takeIf{it.year in 1900..9998}?.toString()?:partial()
    }catch(_:Exception){partial()}
    private fun visible(e:Element):Boolean=(listOf(e)+e.parents()).none {
        it.hasAttr("hidden")||it.attr("aria-hidden").equals("true",true)||it.hasClass("g-hidden")||
            Regex("(?:display:none|visibility:hidden)",RegexOption.IGNORE_CASE).containsMatchIn(it.attr("style").replace(Regex("\\s+"),""))
    }
    private fun canonical(raw:String?):URI?=try {
        PublicMonitorLink.safeUrl(raw)?.let{URI(it)}?.takeIf{it.host=="kad.arbitr.ru"&&it.rawPath.startsWith("/Card/")}
    }catch(_:Exception){null}
    /** Safe link for an explicit human action only; do not make this a scheduler transport. */
    fun manualLink(case:PersonalReaderCase):String?=canonical(case.publicUrl)?.toString()?.takeIf{
        PublicMonitorLink.validRef(case.caseRef)&&number(case.number)!=null&&case.uid==null
    }

    /** Caller must verify actual committed main-frame URL at capture time, not an address typed by user. */
    fun preview(case:PersonalReaderCase,verifiedMainFrameUrl:String?,html:ByteArray,
                explicitUserAction:Boolean):KadManualResult {
        val pinned=manualLink(case)?:return KadManualResult(PublicCourtStatus.UNSUPPORTED)
        if(!explicitUserAction)return KadManualResult(PublicCourtStatus.MANUAL_REQUIRED)
        if(canonical(verifiedMainFrameUrl)?.toString()!=pinned)return KadManualResult(PublicCourtStatus.IDENTITY_MISMATCH)
        if(html.isEmpty()||html.size>PublicCourtMonitor.MAX_HTML)return KadManualResult(PublicCourtStatus.PARTIAL)
        return try{
            val raw=try{Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(html)).toString()}catch(_:Exception){partial()}
            parse(case,raw)
        }catch(e:Failed){KadManualResult(e.status)}
        catch(_:Exception){KadManualResult(PublicCourtStatus.PARTIAL)}
    }
    private fun parse(case:PersonalReaderCase,raw:String):KadManualResult {
        val doc=Jsoup.parse(raw)
        doc.select("script,style,noscript,svg,template").remove()
        val challenges=doc.select(challengeSelectors).filter{visible(it)}
        if(challenges.any{text(it).isNotBlank()||it.childrenSize()>0}||doc.select("input[type=password]").any{visible(it)})
            fail(PublicCourtStatus.MANUAL_REQUIRED)
        val header=doc.select(".b-case-header,#b-case-header")
        if(header.size!=1) {
            if(challenges.isNotEmpty())fail(PublicCourtStatus.MANUAL_REQUIRED)
            if(errorText.containsMatchIn(doc.text()))fail(PublicCourtStatus.UNAVAILABLE)
            partial()
        }
        val candidates=header.single().select(".js-case-header-case_num").mapNotNull{number(text(it))}.distinct()
        if(candidates.isEmpty())partial()
        if(candidates.any{it!=number(case.number)})fail(PublicCourtStatus.IDENTITY_MISMATCH)
        if(doc.select("#chrono_list_content").size!=1)partial()
        val headers=doc.select("#chrono_list_content .b-chrono-item-header").filter{
            !it.hasClass("b-chrono-item-header--vks")&&it.selectFirst(".b-case-instance")!=null
        }
        if(headers.isEmpty()||headers.size>2000)partial()
        val ids=mutableSetOf<String>()
        val productions=headers.map{h->
            val id=h.attr("data-id")
            if(id.isBlank()||id.length>128||!ids.add(id))partial()
            val instance=text(h.selectFirst(".l-col strong"))
            val court=text(h.selectFirst(".instantion-name"))
            if(instance.isBlank()||court.isBlank()||instance.length>128||court.length>256)partial()
            val dateText=text(h.selectFirst(".b-reg-date"))
            val dates=datePattern.findAll(dateText).map{it.value}.distinct().toList()
            if(dates.size>1||dateText.isNotBlank()&&dates.isEmpty())partial()
            val registration=dates.singleOrNull()?.let(::day)
            val result=text(h.selectFirst("h2.b-case-result a"))
            if(result.length>256)partial()
            val hText=text(h.selectFirst(".b-instanceAdditional"))
            val announced=if(hText.isBlank())null else {
                val m=hearingPattern.matchEntire(hText)?:partial()
                val time=m.groupValues[2].takeIf{it.isNotBlank()}?.let{
                    try{val pieces=it.split(':');LocalTime.of(pieces[0].toInt(),pieces[1].toInt()).toString()}catch(_:Exception){partial()}
                }
                KadManualHearing(day(m.groupValues[1]),time,m.groupValues[3])
            }
            KadManualProduction(instance,court,registration,result,announced)
        }
        val rows=doc.select("#chrono_list_content .b-chrono-item").size
        // Intentionally no VERIFIED result. DOM can be paged, collapsed or stale.
        return KadManualResult(PublicCourtStatus.PARTIAL,KadManualPreview(number(case.number)!!,productions,rows))
    }
}
