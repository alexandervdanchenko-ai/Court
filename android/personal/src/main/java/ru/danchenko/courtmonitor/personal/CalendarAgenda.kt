package ru.danchenko.courtmonitor.personal

import java.time.Instant
import java.time.ZoneId
import java.time.LocalDate
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.util.Locale
import ru.danchenko.courtmonitor.core.PersonalReaderCase
import ru.danchenko.courtmonitor.core.PersonalReaderDisplayPolicy
import ru.danchenko.courtmonitor.core.PersonalReaderSnapshot

/** Local projection only. The v3 snapshot contains one next-hearing string per
 * case, not court history, deadlines, tasks or an authoritative hearing ID.
 */
internal enum class AgendaMode(val title:String) {
    DAY("День"), WEEK("Неделя"), MONTH("Месяц"), UPCOMING("Все")
}

internal enum class HearingTime {
    KNOWN, NOT_PROVIDED, UNCONFIRMED
}

internal data class HearingSlot(
    val date:LocalDate,
    val time:LocalTime?,
    val timeState:HearingTime,
) {
    fun timeLabel():String=when(timeState) {
        HearingTime.KNOWN -> time!!.toString()
        HearingTime.NOT_PROVIDED -> "время не указано"
        HearingTime.UNCONFIRMED -> "время не подтверждено"
    }
}

internal data class AgendaRange(val first:LocalDate,val last:LocalDate?) {
    fun includes(date:LocalDate)=!date.isBefore(first) && (last==null || !date.isAfter(last))
}

internal data class AgendaEntry(val case:PersonalReaderCase,val slot:HearingSlot)
internal data class AgendaDay(val date:LocalDate,val entries:List<AgendaEntry>)
internal data class AgendaSelection(val days:List<AgendaDay>,val counts:Map<LocalDate,Int>)
internal data class AgendaCell(val date:LocalDate,val inPeriod:Boolean,val count:Int)

internal object CalendarAgenda {
    // The v3 protocol has no hearing timezone or UTC offset. Preserve the
    // literal court date/clock and never convert it through a device timezone.
    // Moscow is only the explicit reference for "Today" and snapshot timestamps.
    private val referenceZone=ZoneId.of("Europe/Moscow")
    private val snapshotFormat=DateTimeFormatter.ofPattern("dd.MM.uuuu HH:mm",Locale("ru")).withZone(referenceZone)
    const val BASIS_NOTICE="Даты и время заседаний — как в снимке; часовой пояс заседания не передан. «Сегодня» — по Москве."

    fun referenceDate(instant:Instant):LocalDate=instant.atZone(referenceZone).toLocalDate()
    fun snapshotNotice(snapshot:PersonalReaderSnapshot,now:Long):String {
        val stamp="Снимок на "+snapshotFormat.format(Instant.ofEpochSecond(snapshot.generated))+" (МСК)."
        return if(PersonalReaderDisplayPolicy.snapshotStale(snapshot,now))
            stamp+" Снимок старше часа. Это последние известные сведения; проверьте актуальность на ПК."
        else stamp+" Это снимок, а не подтверждение текущей работы мониторинга."
    }

    private val rawPattern=Regex("""^(\d{4}-\d{2}-\d{2}|\d{2}\.\d{2}\.\d{4})(?:[ T](.*))?$""")
    private val clockPattern=Regex("""^([01]?\d|2[0-3]):([0-5]\d)$""")
    private val localDateFormat=DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT)
        .withResolverStyle(ResolverStyle.STRICT)
    private val displayDate=DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT)
    private val monthFormat=DateTimeFormatter.ofPattern("LLLL uuuu",Locale("ru"))
    private val dayHeader=DateTimeFormatter.ofPattern("EEEE, dd MMMM uuuu",Locale("ru"))

    fun parse(raw:String):HearingSlot? {
        val match=rawPattern.matchEntire(raw.trim()) ?: return null
        val head=match.groupValues[1]
        val date=try {
            if(head.contains('.')) LocalDate.parse(head,localDateFormat) else LocalDate.parse(head)
        } catch (_:Exception) { return null }
        // Keep navigation and formatting within a practical civil range.
        if(date.year !in 1900..9998)return null
        val clock=match.groupValues[2].trim()
        if(clock.isEmpty())return HearingSlot(date,null,HearingTime.NOT_PROVIDED)
        val time=clockPattern.matchEntire(clock) ?: return HearingSlot(date,null,HearingTime.UNCONFIRMED)
        val hour=time.groupValues[1].toInt()
        val minute=time.groupValues[2].toInt()
        // Older desktop source _dt() converts missing hearing clocks to 00:00;
        // v3 lacks provenance, so midnight is not a confirmed appointment.
        if(hour==0&&minute==0)return HearingSlot(date,null,HearingTime.UNCONFIRMED)
        return HearingSlot(date,LocalTime.of(hour,minute),HearingTime.KNOWN)
    }

    /** v5 explicitly observed public clock, including an actual 00:00.
     * Legacy next_hearing continues its conservative missing-clock policy. */
    fun slot(case:PersonalReaderCase):HearingSlot? {
        val d=case.details
        val date=d?.hearingDate ?:return parse(case.nextHearing)
        return try{
            val day=LocalDate.parse(date)
            val time=d.hearingTime?.let{LocalTime.parse(it)}
            HearingSlot(day,time,if(time==null)HearingTime.NOT_PROVIDED else HearingTime.KNOWN)
        }catch(_:Exception){null}
    }

    fun dateLabel(day:LocalDate)=day.format(displayDate)
    fun title(slot:HearingSlot)=dateLabel(slot.date)+" · "+slot.timeLabel()
    fun hearingLabel(raw:String):String?=parse(raw)?.let(::title)
        ?: if(raw.isNotBlank())"Дата заседания в снимке не распознана" else null
    fun groupTitle(day:LocalDate,today:LocalDate):String {
        val label=day.format(dayHeader).replaceFirstChar { it.titlecase(Locale("ru")) }
        return when {
            day==today -> "Сегодня · $label"
            day.isBefore(today) -> "$label · дата из снимка уже прошла"
            else -> label
        }
    }

    fun range(mode:AgendaMode,anchor:LocalDate,today:LocalDate):AgendaRange = when(mode) {
        AgendaMode.DAY -> AgendaRange(anchor,anchor)
        AgendaMode.WEEK -> {
            val first=anchor.minusDays((anchor.dayOfWeek.value-1).toLong())
            AgendaRange(first,first.plusDays(6))
        }
        AgendaMode.MONTH -> AgendaRange(anchor.withDayOfMonth(1),anchor.withDayOfMonth(anchor.lengthOfMonth()))
        AgendaMode.UPCOMING -> AgendaRange(today,null)
    }

    fun periodLabel(mode:AgendaMode,anchor:LocalDate,today:LocalDate):String {
        val range=range(mode,anchor,today)
        return when(mode) {
            AgendaMode.DAY -> dateLabel(anchor)
            AgendaMode.WEEK -> dateLabel(range.first)+" - "+dateLabel(range.last!!)
            AgendaMode.MONTH -> anchor.format(monthFormat).replaceFirstChar { it.titlecase(Locale("ru")) }
            AgendaMode.UPCOMING -> "С сегодняшнего дня (МСК)"
        }
    }

    fun shift(mode:AgendaMode,anchor:LocalDate,delta:Long):LocalDate {
        val shifted=try {
            when(mode) {
                AgendaMode.DAY -> anchor.plusDays(delta)
                AgendaMode.WEEK -> anchor.plusWeeks(delta)
                AgendaMode.MONTH -> anchor.plusMonths(delta)
                AgendaMode.UPCOMING -> anchor
            }
        } catch(_:Exception){return anchor}
        return if(shifted.year in 1900..9998)shifted else anchor
    }

    fun cells(mode:AgendaMode,anchor:LocalDate,today:LocalDate,counts:Map<LocalDate,Int>):List<AgendaCell> {
        val period=range(mode,anchor,today)
        val first=when(mode) {
            AgendaMode.MONTH -> period.first.minusDays((period.first.dayOfWeek.value-1).toLong())
            AgendaMode.WEEK -> period.first
            else -> return emptyList()
        }
        val count=if(mode==AgendaMode.MONTH)42 else 7
        return (0 until count).map {
            val day=first.plusDays(it.toLong())
            AgendaCell(day,period.includes(day),counts[day] ?: 0)
        }
    }
}

/** Parses once per presented snapshot. Searching/filtering is in-memory only. */
internal class AgendaIndex(cases:List<PersonalReaderCase>) {
    val unrecognizedCount:Int
    private val entries:List<AgendaEntry>
    init {
        var malformed=0
        entries=cases.mapNotNull { case ->
            val slot=CalendarAgenda.slot(case)
            if(slot==null && case.nextHearing.isNotBlank())malformed++
            slot?.let { AgendaEntry(case,it) }
        }.sortedWith(compareBy<AgendaEntry>{it.slot.date}
            // Missing/ambiguous clocks are a separate date-only group, never midnight.
            .thenBy{it.slot.time != null}
            .thenBy{it.slot.time}
            .thenBy{it.case.number.lowercase(Locale.ROOT)}
            .thenBy{it.case.courtName.lowercase(Locale.ROOT)}
            .thenBy{it.case.instance.lowercase(Locale.ROOT)})
        unrecognizedCount=malformed
    }

    fun select(mode:AgendaMode,anchor:LocalDate,today:LocalDate,query:String):AgendaSelection {
        val needle=query.trim().lowercase(Locale.ROOT)
        val matching=entries.filter { e -> needle.isEmpty() ||
            listOf(e.case.number,e.case.courtName,e.case.instance).any{it.lowercase(Locale.ROOT).contains(needle)}
        }
        val range=CalendarAgenda.range(mode,anchor,today)
        val days=matching.filter{range.includes(it.slot.date)}.groupBy{it.slot.date}
            .map{(date,items)->AgendaDay(date,items)}
        // Counts for the adjacent-day cells are also derived from this snapshot.
        val counts=matching.groupingBy{it.slot.date}.eachCount()
        return AgendaSelection(days,counts)
    }
}
