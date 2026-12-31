package ru.danchenko.courtmonitor.core

/** An OS periodic wake may drain its due backlog in bounded one-shot batches.
 * It is a time window, not a registry limit or a scheduling guarantee. */
data class IndependentMonitorRound(val startedAt:Long,val expiresAt:Long)
data class IndependentMonitorContinuation(val serial:Long,val round:IndependentMonitorRound,val notBefore:Long)
object IndependentMonitorContinuationPolicy {
    const val MIN_DELAY_SECONDS=60L
    const val MAX_ROUND_SECONDS=30*60L
    private const val MAX_EPOCH=4_102_444_800L
    private fun duration(intervalMinutes:Int)=minOf(intervalMinutes*60L,MAX_ROUND_SECONDS)
    fun start(now:Long,intervalMinutes:Int):IndependentMonitorRound {
        require(intervalMinutes in 15..1440 && now in 1..MAX_EPOCH-MAX_ROUND_SECONDS)
        return IndependentMonitorRound(now,now+duration(intervalMinutes))
    }
    fun valid(round:IndependentMonitorRound,now:Long,intervalMinutes:Int):Boolean=
        intervalMinutes in 15..1440 && round.startedAt in 1..MAX_EPOCH-MAX_ROUND_SECONDS &&
            round.expiresAt==round.startedAt+duration(intervalMinutes) && now in round.startedAt until round.expiresAt
    private fun eligible(state:IndependentMonitorSchedule,cases:List<PersonalReaderCase>):List<IndependentMonitorEntry> {
        val current=cases.filter{PublicMonitorLink.validRef(it.caseRef)}.groupBy{it.caseRef!!}
        return state.entries.values.filter{entry->current[entry.ref]?.singleOrNull()?.let{
            IndependentMonitorPolicy.selected(state,it)
        }==true}
    }
    /** Only after a pass budget ended, never schedule idle/future polling. An
     * already due exact selected row must remain; host challenge/backoff wins. */
    fun afterBudget(state:IndependentMonitorSchedule,cases:List<PersonalReaderCase>,round:IndependentMonitorRound,
                    now:Long):IndependentMonitorContinuation? {
        if(!state.enabled || state.active!=null || !valid(round,now,state.intervalMinutes))return null
        val ready=eligible(state,cases).filter{it.dueAt<=now && it.paused==null && it.host !in state.challengedHosts}
            .minOfOrNull{maxOf(it.dueAt,state.hostNotBefore[it.host] ?:1L)} ?:return null
        val notBefore=maxOf(now+MIN_DELAY_SECONDS,ready)
        if(notBefore>=round.expiresAt)return null
        return IndependentMonitorContinuation(state.serial,round,notBefore)
    }
    /** Any intervening claim, configuration edit, resume or disable changes
     * the persisted serial. An old OS job cannot start a second pass. */
    fun mayStart(state:IndependentMonitorSchedule,request:IndependentMonitorContinuation,now:Long):Boolean=
        state.enabled && state.active==null && state.serial==request.serial && request.serial>0 &&
            valid(request.round,now,state.intervalMinutes) && request.notBefore in
                (request.round.startedAt+MIN_DELAY_SECONDS) until request.round.expiresAt && now>=request.notBefore
    data class Progress(val selected:Int,val confirmed:Int,val due:Int,val paused:Int,
                        val latestConfirmed:Long?,val oldestConfirmed:Long?)
    /** Only current exact selected identities; stale removed/edited rows do not inflate coverage. */
    fun progress(record:IndependentMonitorRecord,cases:List<PersonalReaderCase>,now:Long):Progress {
        val state=record.schedule
        val selected=eligible(state,cases)
        val selectedRefs=selected.map{it.ref}.toSet()
        val stamps=record.cache.entries.filter{it.case.caseRef in selectedRefs}.mapNotNull{it.observation?.checkedAt}
        val paused=selected.count{it.paused!=null || it.host in state.challengedHosts}
        val due=selected.count{it.dueAt<=now && it.paused==null && it.host !in state.challengedHosts}
        return Progress(selected.size,stamps.size,due,paused,stamps.maxOrNull(),stamps.minOrNull())
    }
}
