package ru.danchenko.courtmonitor.core

import java.time.LocalDate
import java.time.LocalTime
import java.util.Locale

/** Last-known confirmed public hearing, not a calendar write or live PC lease.
 * Only current active local registry identities become rows. */
data class IndependentCalendarEntry(val case:PersonalReaderCase,val checkedAt:Long) {
    override fun toString()="IndependentCalendarEntry(redacted)"
}
object IndependentCalendarProjection {
    fun samePublicCase(a:PersonalReaderCase,b:PersonalReaderCase):Boolean {
        val x=publicIdentity(a.publicUrl) ?:return false
        return x==publicIdentity(b.publicUrl) && (a.uid==null || b.uid==null || a.uid==b.uid)
    }
    private fun kind(name:String):String=when(name.trim().lowercase(Locale.ROOT)){
        "судебное заседание","заседание"->"hearing"
        "предварительное судебное заседание","предварительное заседание"->"preliminary"
        "беседа"->"conversation"
        "собеседование"->"interview"
        "подготовка дела"->"preparation"
        else->"unknown"
    }
    private val dateTime=Regex("([0-9]{4}-[0-9]{2}-[0-9]{2})(?: ([0-9]{2}:[0-9]{2}))?")
    /** The adapter already selected a confirmed next hearing. Unknown times and
     * ambiguous event rows stay unknown; never infer parties or other facts. */
    fun project(registry:LocalCaseRegistry,record:IndependentMonitorRecord):List<IndependentCalendarEntry>{
        if(registry.registryId!=record.registryId)return emptyList()
        return registry.active().mapNotNull{row->
            val case=registry.monitorCandidate(row.id) ?:return@mapNotNull null
            val observation=record.finding(case)?.observation ?:return@mapNotNull null
            val raw=observation.nextHearing ?:return@mapNotNull null
            val match=dateTime.matchEntire(raw) ?:return@mapNotNull null
            val day=try{LocalDate.parse(match.groupValues[1]).takeIf{it.year in 1900..9998}}catch(_:Exception){null} ?:return@mapNotNull null
            val clock=match.groupValues[2].takeIf{it.isNotBlank()}
            if(clock!=null && runCatching{LocalTime.parse(clock)}.isFailure)return@mapNotNull null
            val event=observation.events.filter{it.date==day.toString()&&it.time==clock&&kind(it.name)!="unknown"}.distinct().singleOrNull()
            val room=event?.place?.trim().orEmpty().takeIf{it.length<=512&&it.none{c->c.code<32||c.code==127||c.code in 0x202a..0x202e||c.code in 0x2066..0x2069}}.orEmpty()
            val details=PersonalCaseDetails(event?.let{kind(it.name)} ?: "unknown",day.toString(),clock,room,
                emptyList(),emptyList(),false)
            IndependentCalendarEntry(case.copy(nextHearing=raw,details=details),observation.checkedAt)
        }
    }
}
