package ru.danchenko.courtmonitor.core

import java.io.ByteArrayOutputStream
import java.net.URI
import java.net.Proxy
import java.net.CookieHandler
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import javax.net.ssl.HttpsURLConnection
import kotlinx.serialization.Serializable
import org.jsoup.Jsoup
import org.jsoup.nodes.Element
import org.jsoup.parser.Parser

/** Independent public observations. This data is NOT a desktop snapshot update. */
@Serializable
enum class PublicCourtStatus {
    VERIFIED, UNCHANGED, UNSUPPORTED, MANUAL_REQUIRED, UNAVAILABLE, IDENTITY_MISMATCH, PARTIAL
}
@Serializable
data class PublicCourtEvent(
    val date:String, val time:String?, val name:String, val result:String, val place:String,
    val hearingType:String?=null // explicit MGS hearing-table provenance, not state rows or legacy cache
) { override fun toString()="PublicCourtEvent(redacted)" }
@Serializable
data class PublicCourtObservation(
    val caseRef:String,val publicUrl:String,val uid:String?,val status:String,val result:String,
    val nextHearing:String?,val checkedAt:Long,val events:List<PublicCourtEvent>,
    val mgsParties:MgsPublicParties?=null
) { override fun toString()="PublicCourtObservation(redacted)" }
data class PublicCourtResult(
    val status:PublicCourtStatus,val observation:PublicCourtObservation?,val changed:Boolean=false
)
/** Confirmable public identity only. Not a complete case or hearing observation. */
class PublicCaseIdentity internal constructor(
    val canonicalUrl:String,val number:String,val court:String,val instance:String,val uid:String?,val checkedAt:Long
) { override fun toString()="PublicCaseIdentity(redacted)" }
sealed interface PublicCaseIdentityDiscovery {
    data class Candidate(val identity:PublicCaseIdentity):PublicCaseIdentityDiscovery
    data class Failed(val reason:PublicCourtStatus):PublicCaseIdentityDiscovery
}
data class PublicCourtResponse(val status:Int,val finalUrl:URI,val contentType:String?,val body:ByteArray,
                               val location:String?=null)
fun interface PublicCourtTransport { fun get(url:URI):PublicCourtResponse }

private class PublicFailure(val status:PublicCourtStatus):Exception()
private fun fail(status:PublicCourtStatus):Nothing=throw PublicFailure(status)

/** One bounded GET, no cookies, credentials, proxy, redirects or persisted response. */
private object DirectPublicCourtTransport:PublicCourtTransport {
    // Same-host courtesy interval for SUDRF and VSRF direct public cards.
    // Bounded metadata cache, not a limit on the number of cases/hosts.
    private val lastPublic=object:LinkedHashMap<String,Long>(32,0.75f,true) {
        override fun removeEldestEntry(eldest:MutableMap.MutableEntry<String,Long>?)=size>256
    }
    @Synchronized override fun get(url:URI):PublicCourtResponse {
        if ((PublicCourtMonitor.canonicalUrl(url.toString())==null && SudrfPublicAdapter.canonicalUrl(url.toString())==null && VsrfPublicAdapter.canonicalUrl(url.toString())==null) || CookieHandler.getDefault()!=null)
            fail(PublicCourtStatus.UNAVAILABLE)
        val paced=SudrfPublicAdapter.canonicalUrl(url.toString())!=null || VsrfPublicAdapter.canonicalUrl(url.toString())!=null
        if(paced) {
            val last=lastPublic[url.host]
            if(last!=null) {
                val delay=(3_000_000_000L-(System.nanoTime()-last))/1_000_000L
                if(delay>0)try{Thread.sleep(delay)}catch(_:InterruptedException){Thread.currentThread().interrupt();fail(PublicCourtStatus.UNAVAILABLE)}
            }
            if(Thread.currentThread().isInterrupted)fail(PublicCourtStatus.UNAVAILABLE)
            lastPublic[url.host]=System.nanoTime()
        }
        val c=url.toURL().openConnection(Proxy.NO_PROXY) as? HttpsURLConnection
            ?: fail(PublicCourtStatus.UNAVAILABLE)
        val deadline=System.nanoTime()+25_000_000_000L
        val done=CountDownLatch(1)
        val expired=AtomicBoolean(false)
        // The socket has per-operation timeouts; the independent deadline also
        // closes a slow-drip response. The one short-lived watchdog never
        // outlives completion by design and owns only this connection.
        val watchdog=Thread({
            try {
                if(!done.await(25,TimeUnit.SECONDS)) {
                    expired.set(true)
                    c.disconnect()
                }
            }catch(_:InterruptedException){}
        },"court-public-deadline")
        watchdog.isDaemon=true
        watchdog.start()
        fun remaining():Int {
            if(expired.get() || Thread.currentThread().isInterrupted)fail(PublicCourtStatus.UNAVAILABLE)
            val ms=(deadline-System.nanoTime())/1_000_000L
            if(ms<=0)fail(PublicCourtStatus.UNAVAILABLE)
            return minOf(8_000L,ms).toInt().coerceAtLeast(1)
        }
        try {
            c.instanceFollowRedirects=false
            c.connectTimeout=5_000;c.readTimeout=8_000;c.useCaches=false
            c.requestMethod="GET"
            c.setRequestProperty("Accept","text/html,application/xhtml+xml")
            c.setRequestProperty("Accept-Encoding","identity")
            c.setRequestProperty("Accept-Language","ru-RU,ru;q=0.9")
            c.setRequestProperty("User-Agent","CourtMonitor public case monitor")
            c.setRequestProperty("Cache-Control","no-store")
            val status=c.responseCode
            remaining()
            val actual=c.url.toURI()
            if(status!=200) return PublicCourtResponse(status,actual,c.contentType,ByteArray(0),c.getHeaderField("Location"))
            val length=c.contentLengthLong
            if(length>PublicCourtMonitor.MAX_HTML || c.contentEncoding?.equals("identity",true)==false)
                fail(PublicCourtStatus.PARTIAL)
            val out=ByteArrayOutputStream(8192)
            c.inputStream.use { input ->
                val buf=ByteArray(8192)
                var emptyReads=0
                while(true) {
                    c.readTimeout=remaining()
                    val n=input.read(buf)
                    remaining()
                    if(n<0)break
                    if(n==0) {
                        if(++emptyReads>=3)fail(PublicCourtStatus.UNAVAILABLE)
                        continue
                    }
                    emptyReads=0
                    if(out.size().toLong()+n>PublicCourtMonitor.MAX_HTML) fail(PublicCourtStatus.PARTIAL)
                    out.write(buf,0,n)
                }
            }
            if(length>=0 && out.size().toLong()!=length)fail(PublicCourtStatus.PARTIAL)
            return PublicCourtResponse(status,actual,c.contentType,out.toByteArray())
        } finally {
            done.countDown()
            c.disconnect()
            if(paced)lastPublic[url.host]=System.nanoTime()
        }
    }
}

object PublicCourtMonitor {
    const val MAX_HTML=2*1024*1024
    private val hosts=setOf("mos-gorsud.ru","www.mos-gorsud.ru")
    private val detail=Regex("/(?:mgs|(?:rs|ms)/[a-z0-9_-]+)/services/cases/[a-z0-9_-]+/details/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
    private val ref=Regex("[0-9a-f]{64}")
    private val numberPattern=Regex("[0-9а-яa-z]{1,5}[-/][0-9а-яa-z/-]{1,50}/[0-9]{4}",RegexOption.IGNORE_CASE)
    private val uidPattern=Regex("[0-9]{2}[A-Z]{2}[0-9]{4}-[0-9]{2}-[0-9]{4}-[0-9]{6}-[0-9]{2}",RegexOption.IGNORE_CASE)
    private val dayFormat=DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT).withResolverStyle(ResolverStyle.STRICT)
    private val timePattern=Regex("([01]?\\d|2[0-3]):([0-5]\\d)")
    private val captcha=Regex("Я не робот|подтвердите, что вы не робот|проверк\\w* браузер|Доступ ограничен|Access denied|DDoS",RegexOption.IGNORE_CASE)
    private val unavailable=Regex("сведения временно недоступны|раздел временно недоступен|ошибка сервера|сервис временно недоступен",RegexOption.IGNORE_CASE)
    private fun norm(s:String)=s.trim().replace(Regex("[\\s\\u00a0]+")," ")
    private fun text(el:Element?):String = norm(el?.text().orEmpty())
    private fun normNumber(s:String?):String? {
        val n=norm(s.orEmpty()).substringBefore('~').substringBefore('∼').substringBefore(" (").replace(" ","")
            .lowercase(Locale.ROOT)
        return if(numberPattern.matches(n))n.replace(Regex("(?<![0-9])0+(?=[0-9])"),"") else null
    }
    private fun normUid(s:String?):String? {
        var u=s.orEmpty().trim().uppercase(Locale.ROOT)
            .replace(Regex("[‐‑‒–—―−]"),"-").replace(Regex("\\s+"),"")
        if(u.length>=4) {
            val abbr=mapOf("РС" to "RS","ОС" to "OS","МС" to "MS","КС" to "KS")[u.substring(2,4)]
            if(abbr!=null)u=u.substring(0,2)+abbr+u.substring(4)
        }
        // Other unknown alphabets fail closed; never invent an identifier.
        return if(uidPattern.matches(u))u else null
    }
    private fun normCourt(s:String):String=norm(s).lowercase(Locale.ROOT).replace('ё','е')
        .replace(Regex("\\s*\\([^)]*\\)\\s*")," ").replace(Regex("\\s+(?:г\\.\\s*москвы|города москвы)$"),"").trim()
    internal fun canonicalUrl(raw:String?):URI?=try {
        if(raw==null || raw.length>512 || raw.any{it<= ' ' || it=='\\'})null
        else URI(raw).let { u ->
            if(u.scheme!="https" || u.host !in hosts || u.rawAuthority!=u.host ||
                u.rawQuery!=null || u.rawFragment!=null || !detail.matches(u.rawPath)) null
            else URI("https://www.mos-gorsud.ru"+u.rawPath)
        }
    }catch(_:Exception){null}
    private fun instance(url:URI):String {
        val section=url.path.substringAfter("/services/cases/").substringBefore('/')
        return when { section.startsWith("appeal") -> "Апелляция";section.startsWith("cassation") -> "Кассация"
            else -> "Первая инстанция" }
    }
    fun support(case:PersonalReaderCase):Boolean {
        if(VsrfPublicAdapter.canonicalUrl(case.publicUrl)!=null)return VsrfPublicAdapter.support(case)
        if(SudrfPublicAdapter.canonicalUrl(case.publicUrl)!=null)
            return SudrfPublicAdapter.support(case,SudrfPublicAdapter.verifiedCourtZone(case))
        val url=canonicalUrl(case.publicUrl) ?: return false
        return ref.matches(case.caseRef.orEmpty()) && normNumber(case.number)!=null &&
            case.courtName.isNotBlank() && case.instance==instance(url) &&
            (case.uid.isNullOrBlank() || normUid(case.uid)!=null)
    }

    /** Only explicit caller action may invoke check. Unsupported cases never reach transport. */
    fun check(case:PersonalReaderCase,previous:PublicCourtObservation?=null,
              transport:PublicCourtTransport=DirectPublicCourtTransport,
              now:Long=System.currentTimeMillis()/1000):PublicCourtResult {
        if(KadManualAdapter.manualLink(case)!=null) {
            // No direct request to KAD. Expose manual requirement even when explicitly asked.
            val old=previous?.takeIf{it.caseRef==case.caseRef&&it.publicUrl==case.publicUrl&&it.uid==case.uid}
            return PublicCourtResult(PublicCourtStatus.MANUAL_REQUIRED,old)
        }
        if(VsrfPublicAdapter.canonicalUrl(case.publicUrl)!=null)return VsrfPublicAdapter.check(case,transport,previous,now)
        if(SudrfPublicAdapter.canonicalUrl(case.publicUrl)!=null)
            return SudrfPublicAdapter.check(case,SudrfPublicAdapter.verifiedCourtZone(case),transport,previous,now)
        val url=canonicalUrl(case.publicUrl)
        val old=previous?.takeIf{it.caseRef==case.caseRef && canonicalUrl(it.publicUrl)==url &&
            (case.uid.isNullOrBlank() || normUid(it.uid)==normUid(case.uid))}
        if(!support(case) || url==null)return PublicCourtResult(PublicCourtStatus.UNSUPPORTED,old)
        try {
            if(now !in 1..4_102_444_800L || (old!=null && now<old.checkedAt))fail(PublicCourtStatus.PARTIAL)
            val html=readMgs(url,transport)
            var fresh=parse(case,url,html,now)
            if(old!=null) {
                // A partial response cannot erase known fields or a still
                // relevant hearing; compare row identity, not mutable results.
                if(old.uid!=null && fresh.uid!=old.uid)fail(PublicCourtStatus.IDENTITY_MISMATCH)
                if(old.status.isNotBlank() && fresh.status.isBlank() || old.result.isNotBlank() && fresh.result.isBlank())
                    fail(PublicCourtStatus.PARTIAL)
                val floor=Instant.ofEpochSecond(now).atOffset(ZoneOffset.ofHours(3)).toLocalDate().minusDays(30)
                val keys=fresh.events.map{Triple(it.date,it.time,it.name)}.toSet()
                fun retained(prior:PublicCourtEvent):Boolean {
                    if(Triple(prior.date,prior.time,prior.name) in keys)return true
                    // The same unique hearing row may gain/lose an explicit stage.
                    // A legacy generic label may have been the old parser's default;
                    // never require that invented name, or infer a missing old row.
                    val literal=prior.date+(prior.time?.let{" "+it} ?: "")
                    val oldAt=old.events.count{it.date==prior.date&&it.time==prior.time}
                    val oldHearing=prior.hearingType!=null || prior.place.isNotBlank() ||
                        (old.nextHearing==literal && oldAt==1 && IndependentCalendarProjection.kind(prior.name)!="unknown")
                    return oldHearing && fresh.events.count{it.date==prior.date&&it.time==prior.time&&it.hearingType!=null}==1
                }
                if(old.events.any{LocalDate.parse(it.date)>=floor && !retained(it)})
                    fail(PublicCourtStatus.PARTIAL)
            }
            // Imported future appointment must not disappear on the first direct
            // check without corresponding evidence in the fetched hearing table.
            if(old==null && case.nextHearing.isNotBlank() && fresh.nextHearing!=case.nextHearing) {
                val known=parseDateTime(case.nextHearing)
                val today=Instant.ofEpochSecond(now).atOffset(ZoneOffset.ofHours(3)).toLocalDate()
                if(known!=null && known.first>=today && fresh.events.none{
                    it.date==known.first.toString() && it.time==known.second?.toString() && (it.result.isNotBlank() || fresh.nextHearing==it.date+(it.time?.let{t->" "+t} ?: ""))
                }) fail(PublicCourtStatus.PARTIAL)
            }
            // A missing/unrecognized parties block is not evidence that parties
            // disappeared. Keep the separately dated last confirmed public roles.
            if(fresh.mgsParties==null && old?.mgsParties!=null)fresh=fresh.copy(mgsParties=old.mgsParties)
            val changed=old!=null && old.copy(checkedAt=fresh.checkedAt,
                mgsParties=old.mgsParties?.let{prior->fresh.mgsParties?.let{prior.copy(checkedAt=it.checkedAt)} ?:prior})!=fresh
            return PublicCourtResult(if(old==null || changed)PublicCourtStatus.VERIFIED else PublicCourtStatus.UNCHANGED,fresh,changed)
        }catch(e:PublicFailure){return PublicCourtResult(e.status,old)}
        catch(_:Exception){return PublicCourtResult(PublicCourtStatus.UNAVAILABLE,old)}
    }
    /** Separate opt-in identity preview. It does not update a registry or return a
     * verified monitoring observation. Transport is explicit; nothing calls this
     * automatically. Ordinary selected-case verification remains strict. */
    fun isDiscoverable(rawUrl:String?):Boolean=canonicalUrl(rawUrl)!=null || SudrfPublicAdapter.canonicalUrl(rawUrl)!=null
    /** Call only after explicit visible user action. No automatic discovery. */
    fun discoverIdentity(rawUrl:String,now:Long):PublicCaseIdentityDiscovery =
        discoverIdentity(rawUrl,DirectPublicCourtTransport,now)

    fun discoverIdentity(rawUrl:String,transport:PublicCourtTransport,now:Long):PublicCaseIdentityDiscovery {
        if(SudrfPublicAdapter.canonicalUrl(rawUrl)!=null)return SudrfPublicAdapter.discoverIdentity(rawUrl,transport,now)
        val url=canonicalUrl(rawUrl) ?: return PublicCaseIdentityDiscovery.Failed(PublicCourtStatus.UNSUPPORTED)
        try {
            if(now !in 1..4_102_444_800L)fail(PublicCourtStatus.PARTIAL)
            val card=readMgsCard(url,readMgs(url,transport))
            val courts=card.courts.map(::norm).distinct()
            if(courts.size!=1)fail(PublicCourtStatus.IDENTITY_MISMATCH)
            val court=norm(courts.single())
            if(!identityText(court,256))fail(PublicCourtStatus.PARTIAL)
            val numbers=card.info.filterKeys(::numberLabel).values.map(::norm).distinct()
            if(numbers.size!=1 || !identityText(numbers.single(),128) || normNumber(numbers.single())==null)
                fail(PublicCourtStatus.IDENTITY_MISMATCH)
            val uid=card.info["Уникальный идентификатор дела"]?.takeIf{it.isNotBlank()}?.let{
                normUid(it) ?: fail(PublicCourtStatus.PARTIAL)
            }
            return PublicCaseIdentityDiscovery.Candidate(PublicCaseIdentity(url.toString(),numbers.single(),court,instance(url),uid,now))
        }catch(e:PublicFailure){return PublicCaseIdentityDiscovery.Failed(e.status)}
        catch(_:Exception){return PublicCaseIdentityDiscovery.Failed(PublicCourtStatus.UNAVAILABLE)}
    }

    private fun identityText(value:String,max:Int)=value.isNotBlank() &&
        Character.codePointCount(value,0,value.length)<=max &&
        value.none{it.code<32 || it.code==127 || it.code in 0x202a..0x202e || it.code in 0x2066..0x2069}

    private fun numberLabel(label:String)=(label.startsWith("Номер дела")||label.startsWith("Номер жалобы"))&&
        !label.contains("связанного")&&!label.contains("инстанции")

    /** Shared response boundary for the existing verified monitor and identity preview. */
    private fun readMgs(url:URI,transport:PublicCourtTransport):String {
        var r=transport.get(url)
        if(r.finalUrl!=url)fail(PublicCourtStatus.IDENTITY_MISMATCH)
        if(r.status in listOf(301,302,307,308)) {
            // A sole www/no-www alias of the identical path is allowed, but
            // redirect handling stays explicit and bounded.
            val to=try{url.resolve(r.location.orEmpty())}catch(_:Exception){null}
            if(to==null || to==url || canonicalUrl(to.toString())!=url)
                fail(PublicCourtStatus.IDENTITY_MISMATCH)
            r=transport.get(to)
            if(r.finalUrl!=to || r.status in 300..399)fail(PublicCourtStatus.IDENTITY_MISMATCH)
        }
        if(r.status in setOf(401,403,429))fail(PublicCourtStatus.MANUAL_REQUIRED)
        if(r.status!=200)fail(PublicCourtStatus.UNAVAILABLE)
        if(r.contentType?.substringBefore(';')?.trim()?.lowercase() !in setOf("text/html","application/xhtml+xml") ||
            r.body.isEmpty() || r.body.size>MAX_HTML)fail(PublicCourtStatus.PARTIAL)
        return Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(r.body)).toString()
    }

    private fun parseDateTime(raw:String):Pair<LocalDate,LocalTime?>? {
        val m=Regex("^([0-9]{2}\\.[0-9]{2}\\.[0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})(?:[ T](.*))?$")
            .matchEntire(norm(raw)) ?: return null
        return try {
            val head=m.groupValues[1]
            val day=if(head.contains('.'))LocalDate.parse(head,dayFormat) else LocalDate.parse(head)
            if(day.year !in 1900..9998)return null
            val clock=m.groupValues[2].trim()
            val time=if(clock.isEmpty())null else {
                val t=timePattern.matchEntire(clock) ?: return null
                LocalTime.of(t.groupValues[1].toInt(),t.groupValues[2].toInt())
            }
            day to time
        }catch(_:Exception){null}
    }
    private data class MgsCard(val doc:org.jsoup.nodes.Document,val courts:List<String>,val info:Map<String,String>)
    private fun readMgsCard(url:URI,html:String):MgsCard {
        val doc=Jsoup.parse(html,url.toString(),Parser.htmlParser().setMaxDepth(128))
        // Visible challenge overrides a stale card underneath it.
        if(doc.selectFirst("iframe[title*=SmartCaptcha], iframe[src*=smartcaptcha], .smart-captcha")!=null ||
           captcha.containsMatchIn(doc.text()))fail(PublicCourtStatus.MANUAL_REQUIRED)
        if(unavailable.containsMatchIn(doc.text()))fail(PublicCourtStatus.PARTIAL)
        val boxes=doc.select(".card-sud")
        if(boxes.size!=1)fail(PublicCourtStatus.PARTIAL)
        doc.select("script,style,svg,noscript,.copy__copy,.copy__copied,.hint").remove()
        val courts=doc.select("ul.breadcrumb li").map{it.text()}.filter{Regex("(?<![\\p{L}\\p{N}_])суд(?![\\p{L}\\p{N}_])",RegexOption.IGNORE_CASE).containsMatchIn(it)}
        val info=mutableMapOf<String,String>()
        for(row in boxes[0].select(".row")) {
            val k=text(row.selectFirst(".left"));val v=text(row.selectFirst(".right"))
            if(k.isBlank() || k in listOf("Стороны","Заявитель","Лица","Участники","Подсудимый"))continue
            if(k in info && info[k]!=v)fail(PublicCourtStatus.PARTIAL)
            info[k]=v
        }
        return MgsCard(doc,courts,info)
    }

    private fun parse(case:PersonalReaderCase,url:URI,html:String,now:Long):PublicCourtObservation {
        val card=readMgsCard(url,html)
        val doc=card.doc
        val actualCourt=card.courts.firstOrNull() ?: fail(PublicCourtStatus.PARTIAL)
        if(normCourt(actualCourt)!=normCourt(case.courtName))fail(PublicCourtStatus.IDENTITY_MISMATCH)
        val info=card.info
        val nums=info.filterKeys(::numberLabel).values.mapNotNull(::normNumber).distinct()
        if(nums.size!=1 || nums.single()!=normNumber(case.number))fail(PublicCourtStatus.IDENTITY_MISMATCH)
        val seenUid=info["Уникальный идентификатор дела"]?.takeIf{it.isNotBlank()}?.let{normUid(it)
            ?:fail(PublicCourtStatus.PARTIAL)}
        if(!case.uid.isNullOrBlank() && seenUid!=normUid(case.uid))fail(PublicCourtStatus.IDENTITY_MISMATCH)
        val nowLocal=Instant.ofEpochSecond(now).atOffset(ZoneOffset.ofHours(3)).toLocalDateTime()
        val floor=nowLocal.toLocalDate().minusDays(30)
        val events=mutableListOf<PublicCourtEvent>();val states=mutableListOf<Pair<LocalDate,String>>()
        var hearingTable=false
        var explicitEmpty=false
        var next:Pair<LocalDate,LocalTime?>?=null
        fun col(keys:List<String>,cells:List<String>,vararg labels:String):String {
            for(label in labels) {
                val idx=keys.indexOfFirst{it.contains(label)}
                if(idx>=0)return cells.getOrElse(idx){""}
            }
            return ""
        }
        for(panel in doc.select("li.tablist__panel")) {
            val tab=doc.select("li.tablist__tab").firstOrNull{it.attr("data-tab")==panel.attr("data-tab")}
            val tabName=text(tab).lowercase(Locale.ROOT)
            if(tabName.contains("заседани") && Regex("судебные заседания не назначены|заседаний не назначено",RegexOption.IGNORE_CASE).containsMatchIn(panel.text()))
                explicitEmpty=true
            for(table in panel.select("table")) {
                val keys=table.select("thead th").map{text(it).lowercase(Locale.ROOT)}
                if(keys.isEmpty())continue
                val isState=keys.any{it.contains("состояние")}&&keys.any{it.contains("дата")}
                val isHearing=keys.any{it.contains("дата")}&&keys.any{it.contains("зал")||it.contains("стадия")}&&keys.any{it.contains("результат")}
                if(!isState && !isHearing)continue
                val rs=table.select("tbody > tr")
                if(rs.isEmpty())continue  // blank table alone is not evidence of no hearing
                if(isHearing)hearingTable=true
                for(row in rs) {
                    val cells=row.select("> td").map{ text(it) }
                    if(cells.size!=keys.size)fail(PublicCourtStatus.PARTIAL)
                    val dt=parseDateTime(col(keys,cells,"дата и время","дата")) ?: fail(PublicCourtStatus.PARTIAL)
                    if(isState) {
                        val state=col(keys,cells,"состояние")
                        if(state.isBlank() || state.length>256)fail(PublicCourtStatus.PARTIAL)
                        states+=dt.first to state
                        if(dt.first>=floor)events+=PublicCourtEvent(dt.first.toString(),dt.second?.toString(),state,"","")
                    } else {
                        val stage=col(keys,cells,"стадия")
                        // The saved MGS type column describes access (e.g. "open"),
                        // not hearing kind. Only the exact stage label proves kind.
                        val hearingKind=IndependentCalendarProjection.kind(stage)
                        val displayStage=stage.ifBlank{"Судебное событие — вид не указан"}
                        val result=col(keys,cells,"результат")
                        val hall=col(keys,cells,"зал")
                        if(stage.length>256 || result.length>256 || hall.length>124)fail(PublicCourtStatus.PARTIAL)
                        if(dt.first>=floor)events+=PublicCourtEvent(dt.first.toString(),dt.second?.toString(),displayStage,result,
                            if(hall.isBlank())"" else "зал "+hall,hearingKind)
                        val future=dt.first>nowLocal.toLocalDate() || (dt.first==nowLocal.toLocalDate() &&
                            (dt.second==null || dt.second!!>=nowLocal.toLocalTime()))
                        if(future && (result.isBlank()||result.startsWith("назнач",true))) {
                            val current=next
                            if(current==null || compareValuesBy(dt,current,{it.first},{it.second ?: LocalTime.MIN})<0)next=dt
                        }
                    }
                    if(events.size>128)fail(PublicCourtStatus.PARTIAL)
                }
            }
        }
        if(!hearingTable && !explicitEmpty)fail(PublicCourtStatus.PARTIAL)
        val status=info["Состояние дела"].orEmpty().ifBlank{
            val last=states.maxOfOrNull{it.first}
            val candidates=states.filter{it.first==last}.map{it.second}.distinct()
            if(candidates.size>1)fail(PublicCourtStatus.PARTIAL)
            candidates.singleOrNull().orEmpty()
        }
        val result=listOf("Результат рассмотрения","Решение по заявлению","Решение суда")
            .firstNotNullOfOrNull{info[it]?.takeIf{v->v.isNotBlank()}}.orEmpty()
        if(status.isBlank() && result.isBlank())fail(PublicCourtStatus.PARTIAL)
        if(status.length>256 || result.length>256)fail(PublicCourtStatus.PARTIAL)
        val hearing=next?.let{it.first.toString()+(it.second?.let{t->" "+t.toString()} ?: "")}
        // Keep the user-selected locator identity unchanged; a newly seen UID
        // is not an implicit authorization to bind or replace it.
        return PublicCourtObservation(case.caseRef!!,case.publicUrl!!,case.uid,status,result,hearing,now,
            events.distinct().sortedWith(compareBy({it.date},{it.time ?: ""},{it.name},{it.result},{it.place})),
            MgsPublicPartyParser.parse(doc,now))
    }
}
