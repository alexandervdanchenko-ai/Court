package ru.danchenko.courtmonitor.core

import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.util.UUID

/** Explicit opt-in; day-only events use the user's chosen notification time,
 * not a fabricated hearing time. This planner never posts notifications. */
data class PersonalReminderPolicy(
    val enabled:Boolean=false,
    val dayTime:LocalTime=LocalTime.of(9,0),
    val dayZone:String="Europe/Moscow",
    val lateToleranceSeconds:Long=900,
) {
    init {
        require(dayZone in ZoneId.getAvailableZoneIds())
        require(lateToleranceSeconds in 0..3600)
    }
}

/** No title, notes or case identifiers in OS wake metadata. The local personal
 * record UUID + revision + offset + scheduled UTC instant identify one wake. */
data class PersonalReminderOccurrence(
    val recordId:String,val revision:Long,val offsetMinutes:Int,val at:Instant,
) {
    init {
        require(UUID.fromString(recordId).toString()==recordId && revision>=1)
        require(offsetMinutes in 0..43200)
    }
    val key:String get()="$recordId:$revision:$offsetMinutes:${at.epochSecond}:${at.nano}"
    override fun toString()="PersonalReminderOccurrence(redacted)"
}
data class PersonalReminderBatch(val at:Instant,val occurrences:List<PersonalReminderOccurrence>) {
    init {
        require(occurrences.isNotEmpty() && occurrences.all{it.at==at})
        require(occurrences.map{it.key}.toSet().size==occurrences.size)
    }
    override fun toString()="PersonalReminderBatch(redacted)"
}

object PersonalCalendarReminderPlanner {
    private fun anchor(draft:PersonalCalendarDraft,policy:PersonalReminderPolicy):Instant? {
        draft.start?.let{return OffsetDateTime.parse(it).toInstant()}
        // Desktop reminders are offsets before the scheduled event. A task
        // due date is used only if the task has no separate schedule.
        val day=(draft.day?:draft.due)?.let{LocalDate.parse(it)}?:return null
        // ZonedDateTime's documented gap/overlap resolution: shift a nonexistent
        // local time forward by the gap, choose the earlier of two offsets.
        // This is a notification preference, not asserted judicial time.
        return ZonedDateTime.of(day,policy.dayTime,ZoneId.of(policy.dayZone)).toInstant()
    }

    private fun occurrences(record:PersonalCalendarRecord,policy:PersonalReminderPolicy):Sequence<PersonalReminderOccurrence> {
        val draft=record.draft?:return emptySequence()
        if(draft.status!="open" || draft.reminders.isEmpty())return emptySequence()
        val anchor=anchor(draft,policy)?:return emptySequence()
        return draft.reminders.asSequence().distinct().map { minutes->
            PersonalReminderOccurrence(record.id,record.version,minutes,anchor.minusSeconds(minutes*60L))
        }
    }

    /** One earliest future batch, no extra polling, past alarms discarded.
     * Caller starts an OS one-shot wake, re-plans on edit/device boot/time
     * settings/permission change, and uses no exact-alarm permission by default.
     * Retain a persistent receipt set for current outstanding occurrences only. */
    fun next(
        state:PersonalCalendarState,policy:PersonalReminderPolicy,now:Instant,
        delivered:Set<String> = emptySet(),
    ):PersonalReminderBatch? {
        if(!policy.enabled)return null
        var nearest:Instant?=null
        val batch=mutableListOf<PersonalReminderOccurrence>()
        for(record in state.records){
            for(event in occurrences(record,policy)){
                if(event.at<now || event.key in delivered)continue
                val best=nearest
                if(best==null || event.at<best){nearest=event.at;batch.clear();batch.add(event)}
                else if(event.at==best)batch.add(event)
            }
        }
        val at=nearest?:return null
        return PersonalReminderBatch(at,batch.sortedBy{it.key})
    }

    /** Re-check the exact alarm batch against the current local calendar and
     * policy. Deleted, completed, edited, early, old or consumed alarms must
     * never notify. A delayed *planned* alarm may deliver within explicit grace;
     * unrelated old reminders do not get resurrected. Caller persists receipts
     * atomically before posting a generic notification and re-plans next wake. */
    fun due(
        state:PersonalCalendarState,policy:PersonalReminderPolicy,scheduled:PersonalReminderBatch,
        now:Instant,delivered:Set<String> = emptySet(),
    ):List<PersonalReminderOccurrence> {
        if(!policy.enabled || now<scheduled.at ||
            now>scheduled.at.plusSeconds(policy.lateToleranceSeconds))return emptyList()
        val expected=scheduled.occurrences.map{it.key}.toHashSet()
        val found=mutableListOf<PersonalReminderOccurrence>()
        for(record in state.records){
            for(event in occurrences(record,policy)){
                if(event.at==scheduled.at && event.key in expected && event.key !in delivered)found.add(event)
            }
        }
        return found.distinctBy{it.key}.sortedBy{it.key}
    }

    /** Keep receipts only while matching a live local record/version/offset.
     * There is no need to accumulate old receipts forever. The next planner
     * never schedules past alarms even after a receipt is pruned. */
    fun retainReceipts(
        state:PersonalCalendarState,policy:PersonalReminderPolicy,delivered:Set<String>,
        now:Instant,
    ):Set<String> {
        if(delivered.isEmpty())return emptySet()
        val cutoff=now.minusSeconds(policy.lateToleranceSeconds)
        return state.records.asSequence().flatMap{occurrences(it,policy)}
            .filter{it.at>=cutoff && it.key in delivered}.map{it.key}.toSet()
    }
}
