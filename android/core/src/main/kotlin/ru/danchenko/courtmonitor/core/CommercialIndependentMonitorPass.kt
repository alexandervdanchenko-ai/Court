package ru.danchenko.courtmonitor.core

import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Consent
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.CurrentAuthority
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Constraints
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.JobTicket

/**
 * Future commercial-only storage/authority seam. Its transaction must read
 * the independently verified account/device grant, exact registry generation,
 * and durable explicit user consent from protected commercial stores under
 * the SAME lock as logout/revocation/selection edits and atomic record writes.
 * A PC grant, personal application store, preview, relay response or display
 * status must never be treated as this source. No provider exists today.
 */
interface CommercialMonitorPassStore {
    fun <T> transaction(action: CommercialMonitorPassTransaction.() -> T): T
}
interface CommercialMonitorPassTransaction {
    fun current(): CommercialMonitorPassSnapshot?
    /** Within transaction: compare expected record then atomically replace in
     * the same commercial scope; evaluate stillCurrent immediately before starting the atomic write; return false on cancellation/conflict/failure. */
    fun save(expected: IndependentMonitorRecord, updated: IndependentMonitorRecord, stillCurrent: () -> Boolean): Boolean
}
data class CommercialMonitorPassSnapshot(
    val authority: CurrentAuthority,
    val consent: Consent,
    val constraints: Constraints,
    val registryId: String,
    val record: IndependentMonitorRecord,
    /** Only current public-only local registry candidates; no raw account,
     * tokens, documents, private notes or portal access supplied here. */
    val publicCandidates: List<PersonalReaderCase>
) {
    override fun toString() = "CommercialMonitorPassSnapshot(redacted)"
}

/** The future runtime explicitly supplies PublicCourtMonitor.check() after
 * separate real public-source acceptance. No implicit default transport.
 * Synthetic tests inject a transport-free checker. */
fun interface CommercialMonitorPublicChecker {
    fun check(case: PersonalReaderCase, prior: PublicCourtObservation?, startedAt: Long): PublicCourtResult
}

/** One bounded pass through the existing independent claim, public parser,
 * encrypted cache contract and result policy. No actual provider, caller,
 * network, timer or Android service activation is installed. */
class CommercialIndependentMonitorPass(
    private val source: CommercialMonitorPassStore,
    private val checker: CommercialMonitorPublicChecker,
    private val now: () -> Long,
    private val pauseShort: (Long) -> Unit = { Thread.sleep(it * 1000L) }
) {
    enum class End { BLOCKED, NO_WORK, DEFERRED, BUDGET, CANCELLED, FAILED }
    private data class Work(val claim: IndependentMonitorClaim,
                            val case: PersonalReaderCase, val prior: PublicCourtObservation?)
    private data class Admission(val nextBudget: IndependentMonitorBudget,
                                 val work: Work? = null, val wait: Long? = null, val end: End? = null)

    private fun stopped(cancelled: () -> Boolean) = cancelled() || Thread.currentThread().isInterrupted
    /** Validate selection against current registry identities, not merely
     * the scalar consent count. The grant binding includes registry identity
     * and revision; records must originate from that dedicated registry. */
    private fun CommercialMonitorPassSnapshot.candidates(ticket: JobTicket, stamp: Long,
                                                         cancelled: () -> Boolean): List<PersonalReaderCase>? {
        if (stopped(cancelled) || !CommercialIndependentMonitorGate.canProceed(authority,consent,ticket,constraints,false,stamp) ||
            registryId != record.registryId || !record.schedule.enabled ||
            record.schedule.intervalMinutes != ticket.intervalMinutes ||
            publicCandidates.any { it.details != null }) return null
        val rows=publicCandidates.filter(PublicCourtMonitor::support).map { it.copy(nextHearing="") }
        if (rows.any { !PublicMonitorLink.validRef(it.caseRef) } ||
            rows.map { it.caseRef }.toSet().size != rows.size) return null
        if (rows.count { IndependentMonitorPolicy.selected(record.schedule,it) } != consent.selectedSupportedCount) return null
        return rows
    }

    private fun CommercialMonitorPassSnapshot.matches(work: Work, rows: List<PersonalReaderCase>, stamp: Long): Boolean =
        record.schedule.active == work.claim && stamp in work.claim.startedAt until work.claim.expiresAt &&
            rows.singleOrNull { it.caseRef == work.claim.ref }?.let {
                IndependentMonitorPolicy.selected(record.schedule,it) && it == work.case
            } == true

    /** cancel/expiry/logout or registry/consent changes are checked before
     * admission, just before I/O, and under the atomic commit lock. A public
     * request already in flight may finish but no result is written if revoked
     * before commit admission. A committed atomic write cannot be undone. */
    fun run(ticket: JobTicket, cancelled: () -> Boolean): End {
        if (stopped(cancelled)) return End.CANCELLED
        return try {
            var budget = IndependentMonitorBudget(now())
            var shortWaits = 0
            while (!stopped(cancelled)) {
                val admission=source.transaction {
                    val snapshot=current() ?: return@transaction Admission(budget,end=End.BLOCKED)
                    val stamp=now()
                    val rows=snapshot.candidates(ticket,stamp,cancelled)
                        ?: return@transaction Admission(budget,end=End.BLOCKED)
                    val (next,step)=snapshot.record.claim(rows,budget,stamp)
                    if(stopped(cancelled)) return@transaction Admission(budget,end=End.CANCELLED)
                    if(next!=snapshot.record && !save(snapshot.record,next) {
                        val fresh=current() ?: return@save false
                        fresh.record==snapshot.record && fresh.candidates(ticket,now(),cancelled)==rows
                    })
                        return@transaction Admission(budget,end=End.FAILED)
                    when(val d=step.decision) {
                        is IndependentMonitorDecision.Check -> Admission(step.budget,Work(d.claim,d.case,next.previous(d.case)))
                        is IndependentMonitorDecision.RetryAfter -> Admission(step.budget,wait=d.epochSeconds)
                        IndependentMonitorDecision.EndPass -> Admission(step.budget,end=End.BUDGET)
                        IndependentMonitorDecision.Disabled -> Admission(step.budget,end=End.BLOCKED)
                        else -> Admission(step.budget,end=End.NO_WORK)
                    }
                }
                budget=admission.nextBudget
                admission.end?.let { return it }
                val work=admission.work
                if(work==null) {
                    val delay=(admission.wait ?: return End.NO_WORK)-now()
                    // Same short courtesy delay as personal runtime, bounded
                    // independently so a frozen clock cannot keep a pass alive.
                    if(delay !in 1..5 || ++shortWaits > IndependentMonitorPolicy.MAX_PER_PASS) return End.DEFERRED
                    if(stopped(cancelled)) return End.CANCELLED
                    pauseShort(delay)
                    continue
                }
                val permitted=source.transaction {
                    val snap=current() ?: return@transaction false
                    val stamp=now()
                    val rows=snap.candidates(ticket,stamp,cancelled) ?: return@transaction false
                    snap.matches(work,rows,stamp)
                }
                if (!permitted || stopped(cancelled)) return End.CANCELLED
                val result=try{checker.check(work.case,work.prior,work.claim.startedAt)}
                    catch(_:Exception){PublicCourtResult(PublicCourtStatus.UNAVAILABLE,work.prior)}
                if(stopped(cancelled)) return End.CANCELLED
                val committed=source.transaction {
                    val snap=current() ?: return@transaction false
                    val stamp=now()
                    val rows=snap.candidates(ticket,stamp,cancelled) ?: return@transaction false
                    if(!snap.matches(work,rows,stamp) || stopped(cancelled)) return@transaction false
                    val next=snap.record.complete(work.claim,work.case,result,stamp)
                    if(stopped(cancelled)) return@transaction false
                    save(snap.record,next) {
                        val fresh=current() ?: return@save false
                        val checkedAt=now()
                        val freshRows=fresh.candidates(ticket,checkedAt,cancelled) ?: return@save false
                        fresh.record==snap.record && fresh.matches(work,freshRows,checkedAt)
                    }
                }
                if(!committed) return End.CANCELLED
            }
            End.CANCELLED
        } catch (_:InterruptedException) {
            Thread.currentThread().interrupt();End.CANCELLED
        } catch (_:Exception) {End.FAILED}
    }
}
