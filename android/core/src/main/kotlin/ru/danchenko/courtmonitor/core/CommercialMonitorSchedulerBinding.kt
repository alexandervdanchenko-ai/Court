package ru.danchenko.courtmonitor.core

/** Only this single commercial job ID is managed. Foreign is a collision;
 * never cancel it. A malformed record owned by our component is cancelled/replaced.
 * The future app-side port must verify the exact component before every mutation.
 */
sealed interface CommercialPendingMonitorJob {
    data object Missing : CommercialPendingMonitorJob
    data object OwnedMalformed : CommercialPendingMonitorJob
    data object Foreign : CommercialPendingMonitorJob
    data object Unavailable : CommercialPendingMonitorJob
    data class Owned(val ticket: CommercialIndependentMonitorGate.JobTicket) : CommercialPendingMonitorJob
}

interface CommercialMonitorSchedulerPort {
    fun inspect(): CommercialPendingMonitorJob
    fun replaceOwned(spec: CommercialIndependentMonitorGate.JobSpec): Boolean
    fun cancelOwned(): Boolean
}

/** Dormant application integration seam. Keep construction and use in core
 * until a real verified local authority provider and persistent consent store
 * are implemented. The future host calls under one lifecycle lock, on explicit
 * changes, on logout/expiry/revocation and startup, not automatically today.
 *
 * The result is only evidence of the pending OS record, NOT an execution or a
 * verified court observation. Recheck the gate and per-case claim before I/O
 * and atomic commit even if the OS reports a matching record.
 */
internal class CommercialMonitorSchedulerBinding(private val port: CommercialMonitorSchedulerPort) {
    enum class State { NOT_SCHEDULED, PENDING, FAILED, FOREIGN_CONFLICT }

    fun reconcile(
        authority: CommercialIndependentMonitorGate.CurrentAuthority?,
        consent: CommercialIndependentMonitorGate.Consent?, now:Long
    ): State {
        val wanted = CommercialIndependentMonitorGate.desired(authority, consent, now)
        return try {
            when (val current = port.inspect()) {
                CommercialPendingMonitorJob.Foreign -> State.FOREIGN_CONFLICT
                CommercialPendingMonitorJob.Unavailable -> State.FAILED
                CommercialPendingMonitorJob.Missing ->
                    if (wanted == null) State.NOT_SCHEDULED else enqueue(wanted)
                CommercialPendingMonitorJob.OwnedMalformed ->
                    if (wanted == null) cancel() else enqueue(wanted)
                is CommercialPendingMonitorJob.Owned -> when {
                    wanted == null -> cancel()
                    wanted.ticket == current.ticket -> State.PENDING
                    else -> enqueue(wanted)
                }
            }
        } catch (_: Exception) { State.FAILED }
    }

    private fun enqueue(spec: CommercialIndependentMonitorGate.JobSpec): State {
        if (!port.replaceOwned(spec)) return State.FAILED
        return when (val actual = port.inspect()) {
            is CommercialPendingMonitorJob.Owned ->
                if(actual.ticket == spec.ticket) State.PENDING else State.FAILED
            CommercialPendingMonitorJob.Foreign -> State.FOREIGN_CONFLICT
            else -> State.FAILED
        }
    }

    private fun cancel(): State {
        if (!port.cancelOwned()) return State.FAILED
        return when (port.inspect()) {
            CommercialPendingMonitorJob.Missing -> State.NOT_SCHEDULED
            CommercialPendingMonitorJob.Foreign -> State.FOREIGN_CONFLICT
            else -> State.FAILED
        }
    }
}
