package ru.danchenko.courtmonitor.core

import java.net.URI
import java.nio.ByteBuffer
import java.nio.charset.Charset
import java.nio.charset.CodingErrorAction
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.util.Locale
import org.jsoup.Jsoup
import org.jsoup.nodes.Element
import org.jsoup.parser.Parser

/**
 * Candidate adapter for already known public sudrf.ru card locators.
 * No search, login, CAPTCHA handling, documents or network implementation.
 * Dispatcher supplies a bounded dedicated GET transport and an explicit verified court timezone.
 */
object SudrfPublicAdapter {
    private val hostPattern=Regex("(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+sudrf\\.ru")
    private val deniedHost=setOf("ej","ej2","lk","login","auth","esia","ejustice","cabinet")
    private val idPattern=Regex("[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
    private val uidPattern=Regex("[0-9]{2}[A-Z]{2}[0-9]{4}-[0-9]{2}-[0-9]{4}-[0-9]{6}-[0-9]{2}")
    private val numberPattern=Regex("[а-яёa-z0-9][а-яёa-z0-9/()-]{1,60}/[0-9]{4}",RegexOption.IGNORE_CASE)
    private val dateFormat=DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT).withResolverStyle(ResolverStyle.STRICT)
    private val timePattern=Regex("([01]?\\d|2[0-3]):([0-5]\\d)")
    private val challenge=Regex("Я не робот|подтвердите, что вы не робот|проверочн\\w* код|проверк\\w* браузер|Доступ ограничен|Access denied|DDoS",RegexOption.IGNORE_CASE)
    private val unavailable=Regex("Информация временно недоступна|сведения временно недоступны|раздел временно недоступен|ошибка сервера",RegexOption.IGNORE_CASE)
    private val noEvents=Regex("Судебные заседания не назначены|заседаний не назначено|движение дела отсутствует",RegexOption.IGNORE_CASE)
    private val hearing=Regex("^(?!Документ:|Местонахождение).*?(?:заседани|собеседовани|подготовка дела|(?<![\\p{L}\\p{N}_])беседа(?![\\p{L}\\p{N}_])|подготовка к судебному разбирательству)",RegexOption.IGNORE_CASE)
    private class Failed(val status:PublicCourtStatus):Exception()
    private fun fail(status:PublicCourtStatus):Nothing=throw Failed(status)
    private fun partial():Nothing=fail(PublicCourtStatus.PARTIAL)
    private fun norm(s:String)=s.trim().replace(Regex("[\\s\\u00a0]+")," ")
    private fun text(el:Element?)=norm(el?.text().orEmpty())
    private fun lower(s:String)=norm(s).lowercase(Locale.ROOT).replace('ё','е')
    private fun number(s:String?):String? {
        val n=norm(s.orEmpty()).replace(Regex("^(ДЕЛО|МАТЕРИАЛ|ЖАЛОБА|ПРОИЗВОДСТВО)\\s*№\\s*",RegexOption.IGNORE_CASE),"")
            .replace(" ","").lowercase(Locale.ROOT)
        return n.takeIf(numberPattern::matches)
    }
    private fun uid(s:String?):String? {
        var u=s.orEmpty().trim().uppercase(Locale.ROOT).replace(Regex("[‐‑‒–—―−]"),"-").replace(Regex("\\s+"),"")
        if(u.length>=4) {
            val a=mapOf("РС" to "RS","ОС" to "OS","МС" to "MS","КС" to "KS")[u.substring(2,4)]
            if(a!=null)u=u.substring(0,2)+a+u.substring(4)
        }
        // Deliberately do not infer ambiguous IDs from keyboard lookalikes.
        return u.takeIf(uidPattern::matches)
    }
    private fun parseQuery(uri:URI):Map<String,String>? {
        val query=uri.rawQuery ?: return null
        val pairs=query.split('&')
        if(pairs.size !in 3..12)return null
        val q=linkedMapOf<String,String>()
        for(pair in pairs) {
            val idx=pair.indexOf('=')
            if(idx<=0 || idx==pair.lastIndex || pair.indexOf('=',idx+1)>=0)return null
            val k=pair.substring(0,idx);val v=pair.substring(idx+1)
            if(q.put(k,v)!=null)return null
        }
        if(q["name"]!="sud_delo" || q["name_op"]!="case")return null
        if(q.keys.intersect(setOf("case_id","case_uid","_uid")).size!=1 ||
            q.keys.containsAll(listOf("delo_id","_deloId")) || q.keys.containsAll(listOf("new","_new")))return null
        for((k,v) in q) {
            val valid=when(k) {
                "name","name_op"->true
                "case_id"->Regex("[0-9]{1,20}").matches(v)&&v.any { it!='0' }
                "case_uid","_uid"->idPattern.matches(v)||uidPattern.matches(v)
                "delo_id","_deloId","srv_num"->Regex("[0-9]{1,10}").matches(v)&&v.any { it!='0' }
                // Classic appellate/cassation cartoteka identifiers use numeric
                // values e.g. 5, 2800001, 2450001, not only booleans.
                "new","_new"->Regex("[0-9]{1,10}").matches(v)
                "_hideJudge"->v=="0"||v=="1"
                else->false
            }
            if(!valid)return null
        }
        return q
    }
    internal fun canonicalUrl(raw:String?):URI?=try {
        val safe=PublicMonitorLink.safeUrl(raw)
        if(safe==null)null else URI(safe).let { u ->
            if(!hostPattern.matches(u.host) || u.host.substringBefore('.') in deniedHost ||
                u.rawPath!="/modules.php" || parseQuery(u)==null)null else u
        }
    }catch(_:Exception){null}

    /**
     * Initial dispatch only where the court-local timezone is unambiguous
     * from the existing desktop-verified Moscow region and Second KSOYU.
     * Other regional sources require explicit verified timezone metadata.
     */
    fun verifiedCourtZone(case:PersonalReaderCase):ZoneId? {
        val h=canonicalUrl(case.publicUrl)?.host ?: return null
        return if(h.endsWith(".mo.sudrf.ru") || h.endsWith("--mo.sudrf.ru") || h=="2kas.sudrf.ru")ZoneId.of("Europe/Moscow") else null
    }
    private fun instance(title:String):String? {
        val t=lower(title)
        return when {
            "кассац" in t || "вступивш" in t -> "Кассация"
            "апелляц" in t -> "Апелляция"
            "первая инстанция" in t || "материал" in t -> "Первая инстанция"
            else -> null
        }
    }
    fun support(case:PersonalReaderCase,courtZone:ZoneId?):Boolean =
        courtZone!=null && canonicalUrl(case.publicUrl)!=null && Regex("[0-9a-f]{64}").matches(case.caseRef.orEmpty()) &&
            number(case.number)!=null && case.courtName.isNotBlank() &&
            case.instance in setOf("Первая инстанция","Апелляция","Кассация") &&
            (case.uid.isNullOrBlank()||uid(case.uid)!=null)

    /** No default transport and no invented timezone. One GET to this exact public card only. */
    fun check(case:PersonalReaderCase, courtZone:ZoneId?, transport:PublicCourtTransport,
              previous:PublicCourtObservation?=null, now:Long=System.currentTimeMillis()/1000):PublicCourtResult {
        val url=canonicalUrl(case.publicUrl)
        val old=previous?.takeIf{it.caseRef==case.caseRef&&canonicalUrl(it.publicUrl)==url&&
            (case.uid.isNullOrBlank()||uid(it.uid)==uid(case.uid))}
        if(!support(case,courtZone)||url==null||courtZone==null)return PublicCourtResult(PublicCourtStatus.UNSUPPORTED,old)
        try {
            if(now !in 1..4_102_444_800L || (old!=null&&now<old.checkedAt))partial()
            val fresh=parse(case,url,readExact(url,transport),courtZone,now)
            val today=Instant.ofEpochSecond(now).atZone(courtZone).toLocalDate();val floor=today.minusDays(30)
            if(old!=null) {
                if(old.uid!=null&&fresh.uid!=old.uid)fail(PublicCourtStatus.IDENTITY_MISMATCH)
                if(old.status.isNotBlank()&&fresh.status.isBlank()||old.result.isNotBlank()&&fresh.result.isBlank())partial()
                val keys=fresh.events.map{Triple(it.date,it.time,it.name)}.toSet()
                if(old.events.any{LocalDate.parse(it.date)>=floor&&Triple(it.date,it.time,it.name) !in keys})partial()
            }
            // Never silently erase a current/future hearing imported from PC or
            // previously verified when a partial table omits it.
            val known=old?.nextHearing ?: case.nextHearing.takeIf{it.isNotBlank()}
            if(known!=null && known!=fresh.nextHearing) {
                val dt=parseKnown(known) ?: partial()
                if(dt.first>=today && fresh.events.none{
                    it.date==dt.first.toString()&&it.time==dt.second?.toString()&&hearing.containsMatchIn(it.name)&&
                        (it.result.isNotBlank()&&!it.result.startsWith("назнач",true))
                })partial()
            }
            val changed=old!=null && old.copy(checkedAt=fresh.checkedAt)!=fresh
            return PublicCourtResult(if(old==null||changed)PublicCourtStatus.VERIFIED else PublicCourtStatus.UNCHANGED,fresh,changed)
        }catch(e:Failed){return PublicCourtResult(e.status,old)}
        catch(_:Exception){return PublicCourtResult(PublicCourtStatus.UNAVAILABLE,old)}
    }
    /** Strict identity preview, distinct from a fully verified hearing. No
     * timezone is needed for number/court/instance; unknown zones still cannot
     * be autonomously monitored by the existing dispatcher. */
    fun discoverIdentity(rawUrl:String,transport:PublicCourtTransport,now:Long):PublicCaseIdentityDiscovery {
        val url=canonicalUrl(rawUrl) ?:return PublicCaseIdentityDiscovery.Failed(PublicCourtStatus.UNSUPPORTED)
        try{
            if(now !in 1..4_102_444_800L)partial()
            val (doc,card,v4)=readHeader(url,readExact(url,transport))
            val nums=card.select(if(v4)".case-num" else ".casenumber").map(::text).distinct()
            if(nums.size!=1)fail(PublicCourtStatus.IDENTITY_MISMATCH)
            val display=norm(nums.single()).replace(Regex("^(ДЕЛО|МАТЕРИАЛ|ЖАЛОБА|ПРОИЗВОДСТВО)\\s*№\\s*",RegexOption.IGNORE_CASE),"")
                .replace(" ","")
            if(number(display)==null || !identityText(display,128))fail(PublicCourtStatus.IDENTITY_MISMATCH)
            // A generic page-title fallback is fine for matching an already
            // selected case, but never sufficient to establish a new court.
            val courts=doc.select(".heading_title").map(::text).distinct()
            if(courts.size!=1 || !identityText(courts.single(),256) ||
                !Regex("(?<![\\p{L}\\p{N}_])суд(?![\\p{L}\\p{N}_])|судебный участок|мировой судья",RegexOption.IGNORE_CASE).containsMatchIn(courts.single()))
                fail(PublicCourtStatus.IDENTITY_MISMATCH)
            val titles=(if(v4)doc else card).select(if(v4)".name-instanse" else ".title").map(::text).distinct()
            if(titles.size!=1)partial()
            val title=lower(titles.single())
            val kinds=listOfNotNull("Кассация".takeIf{"кассац" in title},"Апелляция".takeIf{"апелляц" in title},
                "Первая инстанция".takeIf{"первая инстанция" in title || "первой инстанции" in title})
            if(kinds.size!=1)partial() // do not infer an instance from "материал" alone
            val parsed=readPanels(card,v4,url)
            if(parsed.urlUid!=null && parsed.seenUid!=parsed.urlUid)fail(PublicCourtStatus.IDENTITY_MISMATCH)
            return PublicCaseIdentityDiscovery.Candidate(PublicCaseIdentity(url.toString(),display,courts.single(),kinds.single(),parsed.seenUid,now))
        }catch(e:Failed){return PublicCaseIdentityDiscovery.Failed(e.status)}
        catch(_:Exception){return PublicCaseIdentityDiscovery.Failed(PublicCourtStatus.UNAVAILABLE)}
    }
    private fun identityText(value:String,max:Int)=value.isNotBlank() &&
        Character.codePointCount(value,0,value.length)<=max &&
        value.none{it.code<32 || it.code==127 || it.code in 0x202a..0x202e || it.code in 0x2066..0x2069}

    private fun readExact(url:URI,transport:PublicCourtTransport):String {
        val r=transport.get(url)
        if(r.finalUrl!=url||r.status in 300..399)fail(PublicCourtStatus.IDENTITY_MISMATCH)
        if(r.status in setOf(401,403,429))fail(PublicCourtStatus.MANUAL_REQUIRED)
        if(r.status!=200)fail(PublicCourtStatus.UNAVAILABLE)
        if(r.body.isEmpty()||r.body.size>PublicCourtMonitor.MAX_HTML||
            r.contentType?.substringBefore(';')?.trim()?.lowercase(Locale.ROOT) !in setOf("text/html","application/xhtml+xml"))partial()
        return decode(r)
    }
    private fun decode(r:PublicCourtResponse):String {
        val explicit=Regex("charset\\s*=\\s*[\"']?([a-z0-9_-]+)",RegexOption.IGNORE_CASE)
            .find(r.contentType.orEmpty())?.groupValues?.get(1)
        val prefix=String(r.body.copyOfRange(0,minOf(8192,r.body.size)),Charsets.ISO_8859_1)
        val meta=Regex("<meta[^>]*charset\\s*=\\s*[\"']?([a-z0-9_-]+)",RegexOption.IGNORE_CASE)
            .find(prefix)?.groupValues?.get(1)
        fun encoding(v:String?):Charset?=when(v?.lowercase(Locale.ROOT)){
            null->null
            "utf-8","utf8"->Charsets.UTF_8
            "windows-1251","cp1251"->Charset.forName("windows-1251")
            else->partial()
        }
        val http=encoding(explicit);val html=encoding(meta)
        if(http!=null&&html!=null&&http!=html)partial()
        fun strict(c:Charset)=c.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(r.body)).toString().removePrefix("\uFEFF")
        return try{
            if(http!=null||html!=null)strict(http?:html!!)
            else try{strict(Charsets.UTF_8)}catch(_:Exception){strict(Charset.forName("windows-1251"))}
        }catch(_:Exception){partial()}
    }
    private fun day(s:String):LocalDate=try {
        LocalDate.parse(s,dateFormat).takeIf{it.year in 1900..9998}?:partial()
    }catch(_:Exception){partial()}
    private fun clock(s:String):LocalTime? {
        if(s.isBlank())return null
        val m=timePattern.matchEntire(s)?:partial()
        return LocalTime.of(m.groupValues[1].toInt(),m.groupValues[2].toInt())
    }
    private fun parseKnown(s:String):Pair<LocalDate,LocalTime?>?=try {
        val p=s.trim().split(' ',limit=2)
        LocalDate.parse(p[0]) to clock(p.getOrElse(1){""})
    }catch(_:Exception){null}
    private fun ownRows(table:Element)=table.select("tr").filter{row->
        row.parents().firstOrNull{it.tagName()=="table"}===table && row.children().any{it.tagName() in setOf("td","th")}
    }
    private fun cells(row:Element)=row.children().filter{it.tagName() in setOf("td","th")}.map(::text)
    private data class CardHeader(val doc:org.jsoup.nodes.Document,val card:Element,val v4:Boolean)
    private fun readHeader(url:URI,raw:String):CardHeader {
        val doc=Jsoup.parse(raw,url.toString(),Parser.htmlParser().setMaxDepth(128))
        if(doc.selectFirst("input[name=captcha], iframe[title*=SmartCaptcha], iframe[src*=smartcaptcha], .smart-captcha")!=null||
            challenge.containsMatchIn(doc.text()))fail(PublicCourtStatus.MANUAL_REQUIRED)
        if(unavailable.containsMatchIn(doc.text()))partial()
        doc.select("script,style,svg,noscript,.mobile-lawcase,.block-mobile,[class*=mobile-lawcase],[class*=block-mobile]").remove()
        val modern=doc.select("#case_window").filter{it.selectFirst(".case-num")!=null}
        val classic=doc.select("#content").filter{it.selectFirst(".casenumber")!=null}
        if(modern.size+classic.size!=1)partial()
        val v4=modern.isNotEmpty();val card=if(v4)modern.single() else classic.single()
        return CardHeader(doc,card,v4)
    }
    private data class ParsedPanels(val panels:List<Pair<String,Element>>,val info:Map<String,String>,val seenUid:String?,val urlUid:String?)
    private fun readPanels(card:Element,v4:Boolean,url:URI):ParsedPanels {
        val tabs=linkedMapOf<String,String>()
        for(t in card.select(if(v4)"li[id^=tab_id_]" else "li[id^=tab]")) {
            val id=t.id()
            val key=if(v4)id.removePrefix("tab_id_") else Regex("tab(\\d+)").matchEntire(id)?.groupValues?.get(1)?:continue
            val name=lower(text(t))
            if(key in tabs&&tabs[key]!=name)partial()
            tabs[key]=name
        }
        val panels=mutableListOf<Pair<String,Element>>()
        for(p in card.select(if(v4)"div[id^=tab_content_]" else "div[id^=cont]")) {
            val key=if(v4)p.id().removePrefix("tab_content_") else Regex("cont(\\d+)").matchEntire(p.id())?.groupValues?.get(1)?:continue
            val heading=tabs[key]?:if(v4)when(key){"Case"->"дело";"EventList"->"движение дела";else->""} else lower(text(p.selectFirst("th")))
            panels+=heading to p
        }
        val info=linkedMapOf<String,String>()
        val allowed=setOf("уникальный идентификатор дела","состояние дела","результат рассмотрения","решение","решение суда")
        for((name,p) in panels) {
            if(name !in setOf("дело","материал","производство","жалоба",""))continue
            for(row in p.select("tr")) {
                val c=cells(row)
                if(c.size!=2)continue
                val key=lower(c[0]);if(key !in allowed)continue
                if(key in info&&info[key]!=c[1])partial()
                info[key]=c[1]
            }
        }
        val seen=info["уникальный идентификатор дела"]?.takeIf{it.isNotBlank()}?.let{uid(it)?:partial()}
        val urlUid=parseQuery(url)?.entries?.firstOrNull{it.key in setOf("case_uid","_uid")&&uidPattern.matches(it.value)}?.value
        return ParsedPanels(panels,info,seen,urlUid)
    }
    private fun parse(case:PersonalReaderCase,url:URI,raw:String,zone:ZoneId,now:Long):PublicCourtObservation {
        val (doc,card,v4)=readHeader(url,raw)
        val num=text(card.selectFirst(if(v4)".case-num" else ".casenumber"))
        if(number(num)==null||number(num)!=number(case.number))fail(PublicCourtStatus.IDENTITY_MISMATCH)
        val court=text(doc.selectFirst(".heading_title")?:doc.selectFirst("title"))
        val actualInstance=instance(text((if(v4)doc else card).selectFirst(if(v4)".name-instanse" else ".title")))?:partial()
        if(court.isBlank()||lower(court)!=lower(case.courtName)||actualInstance!=case.instance)fail(PublicCourtStatus.IDENTITY_MISMATCH)
        val (panels,info,seen,urlUid)=readPanels(card,v4,url)
        if(!case.uid.isNullOrBlank()&&seen!=uid(case.uid)||urlUid!=null&&seen!=urlUid)fail(PublicCourtStatus.IDENTITY_MISMATCH)
        val nowLocal=Instant.ofEpochSecond(now).atZone(zone).toLocalDateTime()
        val floor=nowLocal.toLocalDate().minusDays(30)
        val events=mutableListOf<PublicCourtEvent>()
        val states=mutableListOf<Pair<LocalDate,String>>()
        var complete=false
        var next:Pair<LocalDate,LocalTime?>?=null
        fun col(keys:List<String>,vararg labels:String):Int {
            for(label in labels) {
                val found=keys.indices.filter{label in keys[it]}
                if(found.size==1)return found.single()
                if(found.size>1)partial()
            }
            return -1
        }
        for((name,p) in panels) {
            if(!name.contains("движение")&&!name.contains("слушания")&&!name.contains("заседания"))continue
            if(noEvents.containsMatchIn(p.text()))complete=true
            for(table in p.select("table")) {
                val rows=ownRows(table).dropWhile{cells(it).size==1}
                if(rows.isEmpty())continue
                val keys=cells(rows.first()).map(::lower)
                val n=col(keys,"наименование события","событие")
                val d=col(keys,"дата события","дата")
                val t=col(keys,"время")
                val h=col(keys,"место проведения","место","зал")
                val re=col(keys,"результат события","результат")
                if(n<0||d<0||re<0)continue
                val body=rows.drop(1)
                if(body.isEmpty())continue // blank table cannot erase a hearing
                complete=true
                for(row in body) {
                    val c=cells(row)
                    if(c.size!=keys.size)partial()
                    val label=c[n];if(label.isBlank()||label.length>256)partial()
                    val date=day(c[d]);val time=if(t>=0)clock(c[t]) else null
                    val result=c[re];val place=if(h>=0)c[h] else ""
                    if(result.length>256||place.length>124)partial()
                    if(date<nowLocal.toLocalDate()||date==nowLocal.toLocalDate()&&(time==null||time<=nowLocal.toLocalTime()))states+=date to label
                    if(date>=floor)events+=PublicCourtEvent(date.toString(),time?.toString(),label,result,place)
                    if(events.size>128)partial() // existing shared observation envelope; never truncate silently
                    val future=date>nowLocal.toLocalDate()||date==nowLocal.toLocalDate()&&(time==null||time>=nowLocal.toLocalTime())
                    if(future&&hearing.containsMatchIn(label)&&(result.isBlank()||result.startsWith("назнач",true))) {
                        val dt=date to time;val cur=next
                        if(cur==null||compareValuesBy(dt,cur,{it.first},{it.second?:LocalTime.MIN})<0)next=dt
                    }
                }
            }
        }
        if(!complete)partial()
        val status=info["состояние дела"].orEmpty().ifBlank{
            val last=states.maxOfOrNull{it.first}
            val labels=states.filter{it.first==last}.map{it.second}.distinct()
            labels.singleOrNull().orEmpty()
        }
        val result=listOf("результат рассмотрения","решение","решение суда").firstNotNullOfOrNull{info[it]?.takeIf{v->v.isNotBlank()}}.orEmpty()
        if(status.isBlank()&&result.isBlank()&&events.isEmpty()||status.length>256||result.length>256)partial()
        val hearingValue=next?.let{it.first.toString()+(it.second?.let{t->" "+t.toString()}?:"")}
        // Do not change the selected PC locator identity with a newly discovered UID.
        return PublicCourtObservation(case.caseRef!!,case.publicUrl!!,case.uid,status,result,hearingValue,now,
            events.distinct().sortedWith(compareBy({it.date},{it.time?:""},{it.name},{it.result},{it.place})))
    }
}
