package ru.danchenko.courtmonitor.core

import java.net.URI
import java.security.MessageDigest
import kotlinx.serialization.Serializable

/** Pure opt-in scheduling policy. No network, timer, service or WorkManager.
 * The future host must atomically persist each claim before any I/O and retain
 * last-known verified observations in their separate encrypted cache. */
@Serializable
data class IndependentMonitorEntry(
    val ref:String,val identity:String,val host:String,val dueAt:Long,
    val failures:Int=0,val paused:PublicCourtStatus?=null,val manualOnly:Boolean=false
) { override fun toString()="IndependentMonitorEntry(redacted)" }
@Serializable
data class IndependentMonitorClaim(
    val ref:String,val identity:String,val host:String,val startedAt:Long,val expiresAt:Long,val serial:Long,val manual:Boolean=false
) { override fun toString()="IndependentMonitorClaim(redacted)" }
@Serializable
data class IndependentMonitorSchedule(
    val enabled:Boolean=false,val intervalMinutes:Int=30,val serial:Long=0,
    val entries:Map<String,IndependentMonitorEntry> = emptyMap(),
    val hostNotBefore:Map<String,Long> = emptyMap(),
    val challengedHosts:Set<String> = emptySet(),
    val active:IndependentMonitorClaim?=null
) { override fun toString()="IndependentMonitorSchedule(redacted)" }

data class IndependentMonitorBudget(val startedAt:Long,val claimed:Int=0)
sealed interface IndependentMonitorDecision {
    data object Disabled:IndependentMonitorDecision
    data object NoEligibleCases:IndependentMonitorDecision
    data object EndPass:IndependentMonitorDecision
    data class RetryAfter(val epochSeconds:Long):IndependentMonitorDecision
    data class Check(val claim:IndependentMonitorClaim,val case:PersonalReaderCase):IndependentMonitorDecision {
        override fun toString()="IndependentMonitorDecision.Check(redacted)"
    }
}
data class IndependentMonitorStep(
    val schedule:IndependentMonitorSchedule,val budget:IndependentMonitorBudget,val decision:IndependentMonitorDecision
)

object IndependentMonitorPolicy {
    const val MAX_PER_PASS=12 // work-pass budget, NOT registry/case count cap
    const val MAX_PASS_SECONDS=8*60L
    const val LEASE_SECONDS=60L
    private const val MAX_EPOCH=4_102_444_800L
    private val stops=setOf(PublicCourtStatus.MANUAL_REQUIRED,PublicCourtStatus.IDENTITY_MISMATCH,PublicCourtStatus.UNSUPPORTED)
    private fun validTime(now:Long)=now in 1..MAX_EPOCH-86_400L
    private fun checked(now:Long){require(validTime(now))}
    private fun host(url:String)=URI(url).host.lowercase(java.util.Locale.ROOT).let{
        when(it){"mos-gorsud.ru"->"www.mos-gorsud.ru";"www.vsrf.ru"->"vsrf.ru";else->it}
    }
    private fun digest(case:PersonalReaderCase,url:String):String {
        val fields=listOf(case.caseRef.orEmpty(),url,case.number,case.courtName,case.instance,case.uid.orEmpty())
        val d=MessageDigest.getInstance("SHA-256")
        fields.forEach{
            val bytes=it.toByteArray(Charsets.UTF_8)
            d.update(java.nio.ByteBuffer.allocate(4).putInt(bytes.size).array());d.update(bytes)
        }
        // Avoid per-byte String.format overhead for large registries.
        val chars="0123456789abcdef"
        return buildString(64){d.digest().forEach{b->val i=b.toInt() and 255;append(chars[i ushr 4]);append(chars[i and 15])}}
    }
    private fun candidate(case:PersonalReaderCase,now:Long):IndependentMonitorEntry? {
        val ref=case.caseRef?.takeIf(PublicMonitorLink::validRef) ?: return null
        val url=PublicMonitorLink.safeUrl(case.publicUrl) ?: return null
        if(!PublicCourtMonitor.support(case))return null // KAD/manual-only, unknown zones, unsafe identities
        return IndependentMonitorEntry(ref,digest(case,url),host(url),now)
    }
    private fun serial(state:IndependentMonitorSchedule)=Math.addExact(state.serial,1)
    private fun valid(state:IndependentMonitorSchedule):Boolean {
        if(state.serial<0 || state.intervalMinutes !in 15..1440 || (!state.enabled && state.active?.manual==false))return false
        if(state.entries.any{(k,v)->k!=v.ref || !PublicMonitorLink.validRef(v.ref) || !PublicMonitorLink.validRef(v.identity) ||
            v.host.isBlank() || v.dueAt !in 1..MAX_EPOCH || v.failures !in 0..8 || (v.paused!=null && v.paused !in stops)})return false
        if(state.hostNotBefore.any{(_,v)->v !in 1..MAX_EPOCH})return false
        val a=state.active ?:return true
        val e=state.entries[a.ref] ?:return false
        return e.identity==a.identity && e.host==a.host && a.serial==state.serial && (a.manual || !e.manualOnly) &&
            validTime(a.startedAt) && a.expiresAt==a.startedAt+LEASE_SECONDS
    }
    internal fun validated(state:IndependentMonitorSchedule):IndependentMonitorSchedule {require(valid(state));return state}
    fun matches(state:IndependentMonitorSchedule,case:PersonalReaderCase):Boolean {
        val fresh=candidate(case,1) ?:return false
        val existing=state.entries[fresh.ref] ?:return false
        return existing.identity==fresh.identity && existing.host==fresh.host
    }
    fun selected(state:IndependentMonitorSchedule,case:PersonalReaderCase):Boolean =
        matches(state,case) && state.entries[case.caseRef]?.manualOnly==false
    /** Explicit selection only. Unsupported entries must be shown as manual-only
     * by future UI; never quietly enable a new case or expand altered identity.
     * The user's existing 15..1440-minute interval is preserved. */
    fun configure(state:IndependentMonitorSchedule,cases:List<PersonalReaderCase>,enable:Boolean,
                  confirmed:Boolean,now:Long,intervalMinutes:Int=state.intervalMinutes):IndependentMonitorSchedule {
        checked(now);require(valid(state));require(confirmed && intervalMinutes in 15..1440)
        if(!enable)return state.copy(enabled=false,active=null,serial=serial(state),intervalMinutes=intervalMinutes)
        require(state.active==null)
        val chosen=cases.map{candidate(it,now) ?:throw IllegalArgumentException("Unsupported monitor identity")}
        require(chosen.map{it.ref}.toSet().size==chosen.size)
        val entries=state.entries.filterValues{it.manualOnly}+chosen.associate{fresh->fresh.ref to (state.entries[fresh.ref]?.takeIf{
            it.identity==fresh.identity && it.host==fresh.host
        } ?:fresh).copy(manualOnly=false)}
        return state.copy(enabled=true,serial=serial(state),entries=entries,intervalMinutes=intervalMinutes,
            hostNotBefore=state.hostNotBefore.filterValues{it>now})
    }
    /** Explicit human review only, no CAPTCHA solving or bypass. */
    fun resume(state:IndependentMonitorSchedule,ref:String,confirmed:Boolean,now:Long):IndependentMonitorSchedule {
        checked(now);require(valid(state));require(confirmed && state.active==null)
        val old=requireNotNull(state.entries[ref])
        return state.copy(serial=serial(state),entries=state.entries+(ref to old.copy(dueAt=now,failures=0,paused=null)),
            challengedHosts=state.challengedHosts-old.host)
    }

    /** At most one claim per result. Use returned budget and never busy-loop on
     * RetryAfter; the actual OS scheduling/constraints remain a separate gate. */
    fun claimNext(state:IndependentMonitorSchedule,cases:List<PersonalReaderCase>,
                  budget:IndependentMonitorBudget,now:Long):IndependentMonitorStep {
        checked(now);require(valid(state));require(validTime(budget.startedAt)&&now>=budget.startedAt&&budget.claimed in 0..MAX_PER_PASS)
        fun done(s:IndependentMonitorSchedule,d:IndependentMonitorDecision)=IndependentMonitorStep(s,budget,d)
        if(!state.enabled)return done(state,IndependentMonitorDecision.Disabled)
        var current=state
        state.active?.let{a->
            if(now<a.expiresAt)return done(state,IndependentMonitorDecision.RetryAfter(a.expiresAt))
            current=finishInternal(state,a,PublicCourtStatus.UNAVAILABLE,now)
        }
        if(budget.claimed==MAX_PER_PASS || now-budget.startedAt>=MAX_PASS_SECONDS)
            return done(current,IndependentMonitorDecision.EndPass)
        val groups=cases.filter{PublicMonitorLink.validRef(it.caseRef)}.groupBy{it.caseRef!!}
        // No arbitrary case count limit, no request for duplicate refs or changed identity.
        val ordered=current.entries.values.filter{!it.manualOnly && it.paused==null && it.host !in current.challengedHosts}
            .sortedWith(compareBy<IndependentMonitorEntry>{maxOf(it.dueAt,current.hostNotBefore[it.host] ?:1L)}
                .thenBy{it.dueAt}.thenBy{it.ref})
        for(e in ordered){
            val source=groups[e.ref]?.singleOrNull() ?:continue
            val trusted=candidate(source,now) ?:continue
            if(trusted.identity!=e.identity || trusted.host!=e.host)continue
            val due=maxOf(e.dueAt,current.hostNotBefore[e.host] ?:1L)
            if(due>now)return done(current,IndependentMonitorDecision.RetryAfter(due))
            val claim=IndependentMonitorClaim(e.ref,e.identity,e.host,now,now+LEASE_SECONDS,serial(current))
            val next=current.copy(serial=claim.serial,active=claim,hostNotBefore=current.hostNotBefore+(e.host to now+3))
            return IndependentMonitorStep(next,budget.copy(claimed=budget.claimed+1),
                IndependentMonitorDecision.Check(claim,source.copy(details=null)))
        }
        return done(current,IndependentMonitorDecision.NoEligibleCases)
    }
    /** One explicit case only; never turns on the OS schedule or enlarges its automatic scope.
     * Success cadence may be manually refreshed, but host pacing, failed-check
     * deadlines and CAPTCHA/identity pauses cannot be bypassed. */
    fun claimManual(state:IndependentMonitorSchedule,case:PersonalReaderCase,confirmed:Boolean,now:Long):IndependentMonitorStep {
        checked(now);require(valid(state));require(confirmed)
        val budget=IndependentMonitorBudget(now)
        fun done(s:IndependentMonitorSchedule,d:IndependentMonitorDecision)=IndependentMonitorStep(s,budget,d)
        var current=state
        state.active?.let{a->
            if(now<a.expiresAt)return done(state,IndependentMonitorDecision.RetryAfter(a.expiresAt))
            current=finishInternal(state,a,PublicCourtStatus.UNAVAILABLE,now)
        }
        val fresh=candidate(case,now) ?:return done(current,IndependentMonitorDecision.NoEligibleCases)
        val prior=current.entries[fresh.ref]
        // A changed identity needs the normal explicit selection/identity review;
        // do not silently revive a paused or replaced record under the same ref.
        val exact=prior?.takeIf{it.identity==fresh.identity && it.host==fresh.host}
        if(prior!=null && exact==null && !prior.manualOnly)return done(current,IndependentMonitorDecision.NoEligibleCases)
        val entry=exact ?:fresh.copy(manualOnly=true)
        if(entry.paused!=null || entry.host in current.challengedHosts)return done(current,IndependentMonitorDecision.NoEligibleCases)
        val due=maxOf(if(entry.failures>0)entry.dueAt else now,current.hostNotBefore[entry.host] ?:1L)
        if(due>now)return done(current,IndependentMonitorDecision.RetryAfter(due))
        val claim=IndependentMonitorClaim(entry.ref,entry.identity,entry.host,now,now+LEASE_SECONDS,serial(current),manual=true)
        val next=current.copy(serial=claim.serial,active=claim,entries=current.entries+(entry.ref to entry),
            hostNotBefore=current.hostNotBefore+(entry.host to now+3))
        return IndependentMonitorStep(next,budget.copy(claimed=1),IndependentMonitorDecision.Check(claim,case.copy(details=null)))
    }
    /** Update schedule only. Failure cannot delete a verified observation. */
    fun finish(state:IndependentMonitorSchedule,claim:IndependentMonitorClaim,status:PublicCourtStatus,now:Long):IndependentMonitorSchedule {
        checked(now);require(valid(state));require(state.active==claim && now>=claim.startedAt && now<claim.expiresAt)
        return finishInternal(state,claim,status,now)
    }
    private fun finishInternal(state:IndependentMonitorSchedule,claim:IndependentMonitorClaim,status:PublicCourtStatus,now:Long):IndependentMonitorSchedule {
        val old=requireNotNull(state.entries[claim.ref])
        val success=status==PublicCourtStatus.VERIFIED || status==PublicCourtStatus.UNCHANGED
        val failures=if(success)0 else (old.failures+1).coerceAtMost(8)
        val normal=state.intervalMinutes*60L
        val backoff=if(success)normal else minOf(86_400L,normal*(1L shl (failures-1)))
        val hostWait=when(status){
            PublicCourtStatus.MANUAL_REQUIRED->15*60L
            PublicCourtStatus.UNAVAILABLE->60L
            PublicCourtStatus.PARTIAL->15L
            else->3L
        }
        return state.copy(serial=serial(state),active=null,
            entries=state.entries+(old.ref to old.copy(dueAt=now+backoff,failures=failures,paused=status.takeIf{it in stops})),
            hostNotBefore=state.hostNotBefore+(old.host to maxOf(state.hostNotBefore[old.host] ?:1L,now+hostWait)),
            challengedHosts=if(status==PublicCourtStatus.MANUAL_REQUIRED)state.challengedHosts+old.host else state.challengedHosts)
    }
}
