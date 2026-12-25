package ru.danchenko.courtmonitor.core

import java.time.LocalDate
import java.time.LocalTime
import java.util.Locale

/** Last-known confirmed public hearing, not a calendar write or live PC lease.
 * Only current active local registry identities become rows. */
data class IndependentCalendarEntry(val case:PersonalReaderCase,val checkedAt:Long,
                                    val lastAttempt:Long=checkedAt,val lastError:String?=null,val pendingClaimStartedAt:Long?=null) {
    /** Last-known evidence is retained for display, not an export grant after a failed attempt. */
    val latestAttemptVerified:Boolean get()=checkedAt>0 && lastAttempt==checkedAt && lastError==null && pendingClaimStartedAt==null
    override fun toString()="IndependentCalendarEntry(redacted)"
}
object IndependentCalendarProjection {
    fun samePublicCase(a:PersonalReaderCase,b:PersonalReaderCase):Boolean {
        val x=publicIdentity(a.publicUrl) ?:return false
        return x==publicIdentity(b.publicUrl) && (a.uid==null || b.uid==null || a.uid==b.uid)
    }
    /** Suppress duplicates only for fully matching, explicit public hearing
     * facts. A legacy/partial PC snapshot must not hide a phone observation
     * with a different date, clock, type, room or case/proceeding identity. */
    fun sameConfirmedHearing(a:PersonalReaderCase,b:PersonalReaderCase):Boolean {
        if(!samePublicCase(a,b) || a.number!=b.number || a.courtName!=b.courtName || a.instance!=b.instance || a.uid!=b.uid)return false
        val x=a.details ?:return false;val y=b.details ?:return false
        return x.hearingDate!=null && x.hearingDate==y.hearingDate && x.hearingTime!=null && x.hearingTime==y.hearingTime &&
            x.hearingType!="unknown" && x.hearingType==y.hearingType && x.room.isNotBlank() && x.room==y.room
    }
    internal fun kind(name:String):String=when(name.trim().lowercase(Locale.ROOT)){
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
            val finding=record.finding(case) ?:return@mapNotNull null
            val observation=finding.observation ?:return@mapNotNull null
            confirmedHearing(case,observation)?.copy(lastAttempt=finding.lastAttempt,lastError=finding.lastError,
                pendingClaimStartedAt=record.schedule.active?.takeIf{it.ref==case.caseRef}?.startedAt)
        }
    }
    /** Same exact current identity only; shared by the calendar and detail view. */
    fun confirmedHearing(case:PersonalReaderCase,observation:PublicCourtObservation):IndependentCalendarEntry? {
        if(case.caseRef==null || case.caseRef!=observation.caseRef || case.publicUrl!=observation.publicUrl || case.uid!=observation.uid)return null
        val raw=observation.nextHearing ?:return null
        val match=dateTime.matchEntire(raw) ?:return null
        val day=try{LocalDate.parse(match.groupValues[1]).takeIf{it.year in 1900..9998}}catch(_:Exception){null} ?:return null
        val clock=match.groupValues[2].takeIf{it.isNotBlank()}
        if(clock!=null && runCatching{LocalTime.parse(clock)}.isFailure)return null
        val sameTime=observation.events.filter{it.date==day.toString()&&it.time==clock}
        val mgs=PublicCourtMonitor.canonicalUrl(case.publicUrl)!=null
        val event=if(mgs){
            // New MGS rows explicitly identify a hearing even when kind is
            // unknown. A legacy cache may contain the old fabricated name; it
            // cannot prove kind but a unique real room can still be displayed.
            val marked=sameTime.filter{it.hearingType!=null}
            if(marked.isNotEmpty())marked.distinct().singleOrNull()
            else sameTime.filter{it.place.isNotBlank() || kind(it.name)!="unknown"}.distinct().singleOrNull()
        }else sameTime.filter{kind(it.name)!="unknown"}.distinct().singleOrNull()
        val room=event?.place?.trim().orEmpty().takeIf{it.length<=512&&it.none{c->c.code<32||c.code==127||c.code in 0x202a..0x202e||c.code in 0x2066..0x2069}}.orEmpty()
        val type=if(mgs)event?.hearingType ?:"unknown" else event?.let{kind(it.name)} ?:"unknown"
        val details=PersonalCaseDetails(type,day.toString(),clock,room,
            emptyList(),emptyList(),false)
        return IndependentCalendarEntry(case.copy(nextHearing=raw,details=details),observation.checkedAt)
    }
}
