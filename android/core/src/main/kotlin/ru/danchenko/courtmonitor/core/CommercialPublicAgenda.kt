package ru.danchenko.courtmonitor.core

import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.format.ResolverStyle
import java.util.Locale

/** Dormant v3 presentation only. No authorization, fetch, storage or calendar writes.
 * A caller must separately prove a current foreground admission; no caller is wired. */
enum class CommercialAgendaPeriod { CASES, DAY, WEEK, MONTH }
enum class CommercialAgendaClock { PROVIDED, NOT_PROVIDED, UNCONFIRMED }

/** Default calendar anchor follows the Moscow reference day until explicit navigation. */
data class CommercialAgendaAnchor private constructor(val date: LocalDate, val followsReference: Boolean) {
    fun refreshed(now: Instant): CommercialAgendaAnchor {
        if (!followsReference) return this
        val day = CommercialPublicAgenda.referenceDate(now)
        return if (day == date) this else CommercialAgendaAnchor(day, true)
    }

    fun shifted(period: CommercialAgendaPeriod, delta: Long, now: Instant): CommercialAgendaAnchor {
        val base = refreshed(now)
        val moved = CommercialPublicAgenda.shift(period, base.date, delta)
        return if (moved == base.date) base else CommercialAgendaAnchor(moved, false)
    }

    companion object {
        fun current(now: Instant) = CommercialAgendaAnchor(CommercialPublicAgenda.referenceDate(now), true)
    }
}

data class CommercialPublicCaseRow internal constructor(
    val number: String, val court: String, val instance: String,
    val hearingDate: LocalDate?, val hearingTime: LocalTime?,
    val clock: CommercialAgendaClock?, val dateUnrecognized: Boolean
) {
    override fun toString() = "CommercialPublicCaseRow(redacted)"
}

data class CommercialAgendaSelection internal constructor(
    val rows: List<CommercialPublicCaseRow>, val unknownDateCount: Int
) {
    override fun toString() = "CommercialAgendaSelection(redacted)"
}

class CommercialPublicAgenda private constructor(private val cases: List<CommercialPublicCaseRow>) {
    override fun toString() = "CommercialPublicAgenda(redacted)"

    fun select(period: CommercialAgendaPeriod, anchor: LocalDate): CommercialAgendaSelection {
        if (anchor.year !in 1900..9998) return CommercialAgendaSelection(emptyList(), 0)
        val (first,last) = periodRange(period, anchor)
        val visible = if (period == CommercialAgendaPeriod.CASES) cases else cases
            .filter { it.hearingDate?.let { day -> !day.isBefore(first) && !day.isAfter(last) } == true }
            .sortedWith(compareBy<CommercialPublicCaseRow>{it.hearingDate}.thenBy{it.hearingTime == null}
                .thenBy{it.hearingTime}.thenBy{it.number.lowercase(Locale.ROOT)}
                .thenBy{it.court.lowercase(Locale.ROOT)}.thenBy{it.instance.lowercase(Locale.ROOT)})
        // Preserve duplicates: v3 has no verified stable case/proceeding identifiers.
        return CommercialAgendaSelection(visible.toList(), cases.count { it.hearingDate == null })
    }

    companion object {
        private val datePattern = Regex("^([0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{2}\\.[0-9]{2}\\.[0-9]{4})(?:[ T](.*))?$")
        private val timePattern = Regex("^([01]?[0-9]|2[0-3]):([0-5][0-9])$")
        private val dotDate = DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT)
            .withResolverStyle(ResolverStyle.STRICT)
        private val clockFormat = DateTimeFormatter.ofPattern("HH:mm", Locale.ROOT)
        private val referenceZone = ZoneId.of("Europe/Moscow")
        fun referenceDate(now: Instant): LocalDate = now.atZone(referenceZone).toLocalDate()

        private fun periodRange(period: CommercialAgendaPeriod, anchor: LocalDate): Pair<LocalDate, LocalDate> =
            when(period) {
                CommercialAgendaPeriod.CASES, CommercialAgendaPeriod.DAY -> anchor to anchor
                CommercialAgendaPeriod.WEEK -> anchor.minusDays((anchor.dayOfWeek.value-1).toLong()).let { it to it.plusDays(6) }
                CommercialAgendaPeriod.MONTH -> anchor.withDayOfMonth(1) to anchor.withDayOfMonth(anchor.lengthOfMonth())
            }

        /** Labels share the exact filter range; hearing dates/clocks remain civil source values. */
        fun periodLabel(period: CommercialAgendaPeriod, anchor: LocalDate): String {
            if (period == CommercialAgendaPeriod.CASES) return ""
            val (first,last) = periodRange(period, anchor)
            val date = DateTimeFormatter.ofPattern("dd.MM.uuuu", Locale.ROOT)
            val label = when(period) {
                CommercialAgendaPeriod.CASES -> ""
                CommercialAgendaPeriod.DAY -> first.format(date)
                CommercialAgendaPeriod.WEEK -> "${first.format(date)} – ${last.format(date)}"
                CommercialAgendaPeriod.MONTH -> first.format(DateTimeFormatter.ofPattern("MM.uuuu", Locale.ROOT))
            }
            return "$label (период МСК)"
        }

        /** Render civil source fields without inferring or converting the court time zone. */
        fun hearingLabel(row: CommercialPublicCaseRow): String {
            val date = row.hearingDate ?: return if (row.dateUnrecognized)
                "дата заседания в снимке не распознана" else "дата заседания в снимке не указана"
            val clock = when (row.clock) {
                CommercialAgendaClock.PROVIDED -> row.hearingTime?.let {
                    "${it.format(clockFormat)} · время из снимка, часовой пояс не указан"
                } ?: "время не подтверждено"
                CommercialAgendaClock.NOT_PROVIDED -> "время не указано"
                else -> "время не подтверждено"
            }
            return "${date.format(dotDate)}, $clock"
        }

        fun shift(period: CommercialAgendaPeriod, anchor: LocalDate, delta: Long): LocalDate =
            runCatching { when(period) {
                CommercialAgendaPeriod.CASES -> anchor
                CommercialAgendaPeriod.DAY -> anchor.plusDays(delta)
                CommercialAgendaPeriod.WEEK -> anchor.plusWeeks(delta)
                CommercialAgendaPeriod.MONTH -> anchor.plusMonths(delta)
            }.takeIf { it.year in 1900..9998 } ?: anchor }.getOrDefault(anchor)

        private fun safe(s: String) = Character.codePointCount(s,0,s.length) <= 512 &&
            s.none { it.code < 32 || it.code in 127..159 || it.code in 0x202a..0x202e ||
                it.code in 0x2066..0x2069 || it.code == 0x200e || it.code == 0x200f }

        /** Accept only the v3 row shape; reject extended local/private projections.
         * Do not turn malformed source text into a guessed appointment or display raw text. */
        fun create(rows: List<PersonalReaderCase>): CommercialPublicAgenda? {
            val result = ArrayList<CommercialPublicCaseRow>(rows.size)
            for (row in rows) {
                if (row.caseRef != null || row.publicUrl != null || row.uid != null || row.details != null ||
                    !listOf(row.number,row.courtName,row.instance,row.nextHearing).all(::safe)) return null
                val raw = row.nextHearing.trim()
                val match = datePattern.matchEntire(raw)
                val head = match?.groupValues?.get(1)
                val date = head?.let { runCatching {
                    if (it.contains('.')) LocalDate.parse(it,dotDate) else LocalDate.parse(it)
                }.getOrNull()?.takeIf { day -> day.year in 1900..9998 } }
                val timeText = if (date != null) match!!.groupValues[2].trim() else ""
                val clockMatch = timePattern.matchEntire(timeText)
                val time = clockMatch?.let { LocalTime.of(it.groupValues[1].toInt(),it.groupValues[2].toInt()) }
                val clock = when {
                    date == null -> null
                    timeText.isEmpty() -> CommercialAgendaClock.NOT_PROVIDED
                    time == null -> CommercialAgendaClock.UNCONFIRMED
                    else -> CommercialAgendaClock.PROVIDED
                }
                // Canonical v3 emits date-only for unknown time and preserves explicit midnight.
                result.add(CommercialPublicCaseRow(row.number,row.courtName,row.instance,date,time,clock,
                    date == null && raw.isNotBlank()))
            }
            return CommercialPublicAgenda(result.toList())
        }
    }
}
