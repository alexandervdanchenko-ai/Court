package ru.danchenko.courtmonitor.core

import java.net.URI
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.util.Locale

/** Minimal explicit handoff to a native calendar editor; never saves or schedules anything. */
data class NativeCalendarDraft internal constructor(
    val title:String,val beginMillis:Long,val endMillis:Long?,val allDay:Boolean,val zoneId:String,
    val location:String?,val description:String?,val preview:String,
) { override fun toString()="NativeCalendarDraft(redacted)" }

object NativeCalendarHandoff {
    /** Re-check the exact saved revision immediately before an external editor
     * is opened; a changed/deleted/cancelled row requires another user review. */
    fun currentSaved(expected:PersonalCalendarRecord,records:List<PersonalCalendarRecord>):Boolean =
        expected.draft?.status=="open" && records.filter{it.id==expected.id}.singleOrNull()==expected

    /** Local monitoring is mutable while the calendar is visible. Compare the
     * entire exact case and confirmation stamp, not only its hearing date. */
    fun currentIndependent(expected:IndependentCalendarEntry,entries:List<IndependentCalendarEntry>):Boolean {
        val ref=expected.case.caseRef ?:return false
        return expected.latestAttemptVerified && entries.filter{it.case.caseRef==ref}.singleOrNull()==expected
    }
    private val datePattern=Regex("([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{2}\\.[0-9]{2}\\.[0-9]{4})(?:[ T]([0-9]{1,2}:[0-9]{2}))?")
    private val dotDate=DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT).withResolverStyle(ResolverStyle.STRICT)
    private fun safe(s:String,required:Boolean=true)=(!required || s.isNotBlank()) && s.length<=512 &&
        s.none{it.code<32 || it.code==127 || it.code in 0x202a..0x202e || it.code in 0x2066..0x2069}
    private fun utcDay(day:LocalDate)=day.atStartOfDay().toInstant(ZoneOffset.UTC).toEpochMilli()
    private fun type(value:String)=when(value){
        "hearing"->"Судебное заседание";"preliminary"->"Предварительное заседание";"conversation"->"Беседа"
        "interview"->"Собеседование";"preparation"->"Подготовка дела";else->"Судебное событие (вид не указан)"
    }

    /** Only the explicitly observed details carry clock provenance. Legacy midnight/date strings alone are insufficient. */
    fun publicHearing(case:PersonalReaderCase):NativeCalendarDraft?=runCatching {
        require(PublicMonitorLink.eligible(case) && safe(case.number) && safe(case.courtName) && safe(case.instance,false))
        val url=requireNotNull(PublicMonitorLink.safeUrl(case.publicUrl))
        val detail=requireNotNull(case.details).validated()
        val day=LocalDate.parse(requireNotNull(detail.hearingDate))
        val time=detail.hearingTime?.let{LocalTime.parse(it)}
        // If both projections are supplied, a conflicting literal date/known
        // clock is not safe to export. Legacy 00:00 is specifically ambiguous.
        if(case.nextHearing.isNotBlank()){
            val m=requireNotNull(datePattern.matchEntire(case.nextHearing.trim()))
            val rawDay=if(m.groupValues[1].contains('.'))LocalDate.parse(m.groupValues[1],dotDate) else LocalDate.parse(m.groupValues[1])
            require(rawDay==day)
            if(m.groupValues[2].isNotBlank()){
                val parts=m.groupValues[2].split(':');val raw=LocalTime.of(parts[0].toInt(),parts[1].toInt())
                require(raw==LocalTime.MIDNIGHT || raw==time)
            }
        }
        val host=URI(url).host.lowercase(Locale.ROOT)
        // Reuse only source zones demonstrated in the existing public adapters;
        // never infer an arbitrary court timezone from the device or a court name.
        val zone=when {
            host in setOf("mos-gorsud.ru","www.mos-gorsud.ru") && PublicCourtMonitor.support(case)->ZoneId.of("Europe/Moscow")
            else->SudrfPublicAdapter.verifiedCourtZone(case)?.takeIf{SudrfPublicAdapter.support(case,it)}
        }
        val civil=time?.let{LocalDateTime.of(day,it)}
        val offset=if(civil!=null && zone!=null)zone.rules.getValidOffsets(civil).singleOrNull() else null
        val timed=civil!=null && offset!=null
        val clock=when {
            time==null->"Время не указано судом. Это отметка даты, не заседание на весь день."
            !timed->"Время по карточке: $time; часовой пояс или смещение не подтверждены. Это отметка даты, не заседание на весь день."
            else->"Начало по карточке: $time (${zone!!.id}); время окончания не указано."
        }
        val title=(if(timed)"" else "Дата: ")+type(detail.hearingType)+" — дело "+case.number
        val location=listOf(case.courtName,detail.room.takeIf{it.isNotBlank()}?.let{"Зал / кабинет: $it"}).filterNotNull().joinToString(", ")
        val description=listOf("Дело: ${case.number}","Суд: ${case.courtName}",case.instance.takeIf{it.isNotBlank()}?.let{"Инстанция: $it"},
            "Вид: ${type(detail.hearingType)}","Дата: $day",clock,"Официальная карточка: $url",
            "Проверьте актуальность на сайте суда перед сохранением.").filterNotNull().joinToString("\n")
        NativeCalendarDraft(title,if(timed)civil!!.toInstant(offset!!).toEpochMilli() else utcDay(day),
            if(timed)null else utcDay(day.plusDays(1)),!timed,if(timed)zone!!.id else "UTC",location,description,
            "$title\n$location\n$description")
    }.getOrNull()

    /** Saved, open user-authored meetings only. Notes, case reference, category,
     * reminders, and private location are intentionally not transferred. */
    fun meeting(record:PersonalCalendarRecord):NativeCalendarDraft?=runCatching {
        val d=requireNotNull(record.draft).validated()
        require(d.kind=="meeting" && d.status=="open")
        if(d.day!=null){
            val first=PersonalCalendarDraft.civil(d.day);val last=PersonalCalendarDraft.civil(d.dayEnd?:d.day)
            NativeCalendarDraft(d.title,utcDay(first),utcDay(last.plusDays(1)),true,"UTC",null,null,
                "${d.title}\nВесь день: $first — $last\nЗаметки, место и связанные дела не передаются.")
        }else{
            val start=OffsetDateTime.parse(requireNotNull(d.start));val end=OffsetDateTime.parse(requireNotNull(d.end))
            val zone=requireNotNull(d.tzid)
            NativeCalendarDraft(d.title,start.toInstant().toEpochMilli(),end.toInstant().toEpochMilli(),false,zone,null,null,
                "${d.title}\nНачало: $start\nОкончание: $end\nЧасовой пояс: $zone\nЗаметки, место и связанные дела не передаются.")
        }
    }.getOrNull()

    /** Dated, saved note only. Explicit includeBody choice is independent
     * of the normal meeting export; never creates a date for an undated note,
     * nor exports linkage/category/location/reminders. */
    fun note(record:PersonalCalendarRecord,includeBody:Boolean=false):NativeCalendarDraft?=runCatching {
        val d=requireNotNull(record.draft).validated()
        require(d.kind=="note" && d.status=="open" && (d.day!=null || d.start!=null))
        val description=d.notes.takeIf{includeBody && it.isNotEmpty()}
        val transfer=if(description!=null)"Текст заметки:\n$description" else "Текст заметки не передаётся."
        val notice="$transfer\nСвязь с делом, место, категория и напоминания не передаются."
        if(d.day!=null){
            val first=PersonalCalendarDraft.civil(d.day);val last=PersonalCalendarDraft.civil(d.dayEnd?:d.day)
            NativeCalendarDraft(d.title,utcDay(first),utcDay(last.plusDays(1)),true,"UTC",null,description,
                "${d.title}\nСобытие на дату: $first - $last\n$notice")
        }else{
            val start=OffsetDateTime.parse(requireNotNull(d.start));val end=OffsetDateTime.parse(requireNotNull(d.end))
            val zone=requireNotNull(d.tzid)
            NativeCalendarDraft(d.title,start.toInstant().toEpochMilli(),end.toInstant().toEpochMilli(),false,zone,null,description,
                "${d.title}\nНачало: $start\nОкончание: $end\nЧасовой пояс: $zone\n$notice")
        }
    }.getOrNull()
}
