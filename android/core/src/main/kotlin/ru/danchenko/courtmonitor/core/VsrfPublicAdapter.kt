package ru.danchenko.courtmonitor.core

import java.net.URI
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.util.Locale
import org.jsoup.Jsoup
import org.jsoup.nodes.TextNode

/** Exact public VSRF production card, server-rendered, without personal search, login or UID guessing.
 * Repeated productions or ambiguous hearing data remain manual until a richer identity model is tested. */
object VsrfPublicAdapter {
    private val numberPattern=Regex("(?:[0-9]{1,3}-)?[А-ЯЁ]{1,5}[0-9]{2}-[0-9]+[0-9А-ЯЁA-Z()\\-]*")
    private val datePattern=Regex("[0-9]{2}\\.[0-9]{2}\\.[0-9]{4}")
    private val dateFormat=DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT).withResolverStyle(ResolverStyle.STRICT)
    private val zone=ZoneId.of("Europe/Moscow")
    private val challenge=Regex("Я не робот|подтвердите, что вы не робот|проверочн\\w* код|проверк\\w* браузер|Доступ ограничен|Access denied|Captcha",RegexOption.IGNORE_CASE)
    private val unavailable=Regex("Сервис временно недоступен|сведения временно недоступны|ошибка сервера",RegexOption.IGNORE_CASE)
    private val finalResult=Regex("отказано|передан[аоы]? .*для рассмотрения|возвращен|оставлен|отменен|изменен|удовлетвор|прекращ|снят",RegexOption.IGNORE_CASE)
    private val hearing=Regex("(?:назначен[ао]?|отложен[ао]?|перенесен[ао]?).{0,80}(?:заседани|рассмотрени)|(?:заседани|рассмотрени).{0,80}(?:назначен|отложен|перенесен)",RegexOption.IGNORE_CASE)
    private class Failed(val status:PublicCourtStatus):Exception()
    private fun fail(s:PublicCourtStatus):Nothing=throw Failed(s)
    private fun partial():Nothing=fail(PublicCourtStatus.PARTIAL)
    private fun norm(s:String)=s.trim().replace(Regex("[\\s\\u00a0]+")," ")
    private fun number(s:String)=norm(s).uppercase(Locale.ROOT).takeIf{it.length<=72&&numberPattern.matches(it)}
    private fun day(s:String):LocalDate=try {
        LocalDate.parse(s,dateFormat).takeIf{it.year in 1900..9998}?:partial()
    }catch(_:Exception){partial()}
    internal fun canonicalUrl(raw:String?):URI?=try {
        PublicMonitorLink.safeUrl(raw)?.let{URI(it)}?.takeIf{it.host in setOf("www.vsrf.ru","vsrf.ru") &&
            it.path.startsWith("/lk/practice/claims/")}?.let{URI("https://www.vsrf.ru"+it.rawPath)}
    }catch(_:Exception){null}
    fun support(c:PersonalReaderCase):Boolean=canonicalUrl(c.publicUrl)!=null&&PublicMonitorLink.validRef(c.caseRef)&&
        number(c.number)!=null&&c.uid==null&&c.instance=="Верховный Суд РФ"&&
        norm(c.courtName).lowercase(Locale.ROOT) in setOf("верховный суд российской федерации","верховный суд рф")
    fun check(c:PersonalReaderCase,transport:PublicCourtTransport,previous:PublicCourtObservation?,now:Long):PublicCourtResult {
        val url=canonicalUrl(c.publicUrl)
        val old=previous?.takeIf{it.caseRef==c.caseRef&&it.publicUrl==c.publicUrl&&it.uid==c.uid}
        if(!support(c)||url==null)return PublicCourtResult(PublicCourtStatus.UNSUPPORTED,old)
        try {
            if(now !in 1..4_102_444_800L || (old!=null&&now<old.checkedAt))partial()
            val r=transport.get(url)
            if(r.finalUrl!=url||r.status in 300..399)fail(PublicCourtStatus.IDENTITY_MISMATCH)
            if(r.status in setOf(401,403,429))fail(PublicCourtStatus.MANUAL_REQUIRED)
            if(r.status!=200)fail(PublicCourtStatus.UNAVAILABLE)
            if(r.body.isEmpty()||r.body.size>PublicCourtMonitor.MAX_HTML||
                r.contentType?.substringBefore(';')?.trim()?.lowercase(Locale.ROOT) !in setOf("text/html","application/xhtml+xml"))partial()
            val html=try{Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(r.body)).toString()}catch(_:Exception){partial()}
            val fresh=parse(c,html,now)
            val floor=Instant.ofEpochSecond(now).atZone(zone).toLocalDate().minusDays(30)
            if(old!=null) {
                val keys=fresh.events.map{it.date to it.name}.toSet()
                if(old.events.any{LocalDate.parse(it.date)>=floor&&(it.date to it.name) !in keys}||
                    old.result.isNotBlank()&&fresh.result.isBlank()||old.nextHearing!=null)partial()
            }
            // This public production page has no demonstrated structured hearing schedule.
            // Never fabricate a date/time or erase an imported appointment.
            if(c.nextHearing.isNotBlank())partial()
            val changed=old!=null&&old.copy(checkedAt=fresh.checkedAt)!=fresh
            return PublicCourtResult(if(old==null||changed)PublicCourtStatus.VERIFIED else PublicCourtStatus.UNCHANGED,fresh,changed)
        }catch(e:Failed){return PublicCourtResult(e.status,old)}
        catch(_:Exception){return PublicCourtResult(PublicCourtStatus.UNAVAILABLE,old)}
    }
    private fun parse(c:PersonalReaderCase,html:String,now:Long):PublicCourtObservation {
        val doc=Jsoup.parse(html)
        doc.select("script,style,noscript,svg,template").remove()
        if(doc.select("input[name*=captcha],iframe[src*=captcha],input[type=password]").isNotEmpty()||challenge.containsMatchIn(doc.text()))
            fail(PublicCourtStatus.MANUAL_REQUIRED)
        if(unavailable.containsMatchIn(doc.text()))fail(PublicCourtStatus.UNAVAILABLE)
        val lines=mutableListOf<String>()
        // Same visible text-node segmentation as the desktop BeautifulSoup parser.
        doc.body().nodeStream().filter{it is TextNode}.forEach{
            val line=norm((it as TextNode).text())
            if(line.isNotEmpty())lines.add(line)
        }
        if(lines.size>30000)partial()
        val start=lines.indexOfLast{it=="Карточка производства"}
        if(start<0)partial()
        val card=lines.drop(start+1).takeWhile{!it.startsWith("ВЕРХОВНЫЙ СУД РОССИЙСКОЙ ФЕДЕРАЦИИ")}
        val headers=card.indices.filter{i->
            number(card[i].trimEnd('.', ' '))!=null&&card.getOrNull(i+1)?.let{it=="."||it.startsWith("Жалоба")||it.startsWith("Дело")||it.startsWith("Материал")}==true
        }
        if(headers.isEmpty())partial()
        if(headers.any{number(card[it].trimEnd('.', ' '))!=number(c.number)})fail(PublicCourtStatus.IDENTITY_MISMATCH)
        if(headers.size!=1)partial() // repeated same-number complaints have distinct lower-case identities
        val body=card.drop(headers.single()+1)
        val infoAt=body.indexOf("Ключевые сведения")
        val movementAt=body.indexOf("Ход рассмотрения")
        if(infoAt<0||movementAt<=infoAt||body.count{it=="Ход рассмотрения"}!=1)partial()
        val head=body.take(infoAt)
        val info=body.subList(infoAt+1,movementAt).takeWhile{it!="Участники"&&!it.startsWith("Показать подробную")}
        val receivedFromInfo=info.indices.filter{info[it]=="Дата поступления:"}.map{info.getOrNull(it+1)?:partial()}
        val dates=(head.filter{datePattern.matches(it)}+receivedFromInfo).distinct()
        if(dates.size!=1||!datePattern.matches(dates.single()))partial()
        val received=day(dates.single())
        val today=Instant.ofEpochSecond(now).atZone(zone).toLocalDate()
        if(received>today)partial()
        val floor=today.minusDays(30)
        val movement=body.drop(movementAt+1)
        // A truncated response ending mid-tab must not look complete.
        val end=movement.indexOfFirst{it.startsWith("Показать подробную информацию")}
        if(end<0)partial()
        val move=movement.take(end)
        val rows=mutableListOf<Pair<LocalDate,String>>()
        var i=0
        while(i<move.size) {
            if(!move[i].matches(Regex("[0-9]{1,9}"))||move.getOrNull(i+1)?.let{datePattern.matches(it)}!=true)partial()
            val date=day(move[i+1])
            val from=i+2
            i=from
            while(i<move.size&&!(move[i].matches(Regex("[0-9]{1,9}"))&&move.getOrNull(i+1)?.let{datePattern.matches(it)}==true))i++
            val event=norm(move.subList(from,i).joinToString(" "))
            if(date<received||date>today||event.isBlank()||event.length>256||hearing.containsMatchIn(event))partial()
            rows.add(date to event)
            if(rows.size>2000)partial()
        }
        if(rows.isEmpty()||rows.distinct().size!=rows.size)partial()
        val latestDate=rows.maxOf{it.first}
        val latest=rows.filter{it.first==latestDate}.map{it.second}.distinct().singleOrNull()?:partial()
        val kind=head.firstOrNull{it.startsWith("Жалоба")||it.startsWith("Дело")||it.startsWith("Материал")}?.substringBefore(' ')?:partial()
        val events=(listOf(received to "Поступление: $kind")+rows).filter{it.first>=floor}
            .map{PublicCourtEvent(it.first.toString(),null,it.second,"","")}.distinct().sortedWith(compareBy({it.date},{it.name}))
        if(events.size>128)partial() // shared observation envelope; never silently truncate
        return PublicCourtObservation(c.caseRef!!,c.publicUrl!!,c.uid,latest,
            latest.takeIf{finalResult.containsMatchIn(it)}.orEmpty(),null,now,events)
    }
}
