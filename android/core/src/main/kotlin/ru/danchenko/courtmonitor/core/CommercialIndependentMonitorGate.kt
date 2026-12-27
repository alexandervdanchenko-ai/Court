package ru.danchenko.courtmonitor.core

/**
 * Dormant commercial Android host boundary for independent public-source checks.
 *
 * The current CommercialReaderActivity has neither a durable independently
 * authorised local case registry nor a phone background grant; it MUST NOT
 * supply CurrentAuthority. Only a future verified local authority provider may
 * supply it, under the same lock used for its consent, registry, and logout.
 *
 * This is a pure scheduler/worker contract, not an Android service. It never
 * contacts a court or PC, opens a login, reads a token or schedules work itself.
 * The future host must use the existing IndependentMonitorRecord/Policy and
 * PublicCourtMonitor support/check admission, atomic claims and cache; do not
 * implement a second parser or a second per-case retry engine here.
 */
internal object CommercialIndependentMonitorGate {
    // Separate from the personal app's JOB_ID 0x434d31 and continuation IDs.
    const val JOB_ID = 0x434d41
    const val MIN_INTERVAL_MINUTES = 15
    const val MAX_INTERVAL_MINUTES = 1440
    const val MIN_BACKOFF_SECONDS = 30L
    private const val MAX_EPOCH = 4_102_444_800L
    private val digest = Regex("[0-9a-f]{64}")

    /** Opaque domain-separated binding of verified account/session, independent
     * device, local registry ID AND revision; no raw identity or bearer here.
     * Expiry must come from the authoritative verifier, not from disk consent.
     */
    data class CurrentAuthority(val binding: String, val validUntil: Long,
                                val publicRegistryReady: Boolean) {
        override fun toString() = "CurrentAuthority(redacted)"
    }

    /** Persist only after the user explicitly chose the exact local public
     * cases and interval, using an always-increasing local consent generation.
     * selectedSupportedCount comes from IndependentMonitorPolicy selection;
     * unsupported/manual-only rows can never increase it.
     */
    data class Consent(val binding: String, val generation: Long,
                       val enabled: Boolean, val intervalMinutes: Int,
                       val selectedSupportedCount: Int) {
        override fun toString() = "Consent(redacted)"
    }

    data class JobTicket(val binding: String, val generation: Long,
                         val intervalMinutes: Int) {
        override fun toString() = "JobTicket(redacted)"
    }
    data class JobSpec(val ticket: JobTicket) {
        val jobId = JOB_ID
        val networkConnected = true
        val batteryNotLow = true
        val storageNotLow = true
        // Future host may persist only after the local authority/consent
        // store and boot lifecycle are accepted; no reboot registration now.
        val persisted = false
        val intervalMillis = ticket.intervalMinutes * 60_000L
        val exponentialBackoffMillis = MIN_BACKOFF_SECONDS * 1000L
        override fun toString() = "JobSpec(redacted)"
    }
    enum class Action { NONE, KEEP, CANCEL, REPLACE_UNIQUE }
    data class Plan(val action: Action, val desired: JobSpec? = null)
    data class Constraints(val userUnlocked: Boolean, val networkConnected: Boolean,
                           val batteryNotLow: Boolean, val storageNotLow: Boolean)

    internal fun desired(
        authority: CurrentAuthority?, consent: Consent?, now: Long
    ): JobSpec? {
        if (authority == null || consent == null || now !in 1..MAX_EPOCH ||
            !authority.publicRegistryReady || !digest.matches(authority.binding) ||
            authority.validUntil !in 1..MAX_EPOCH || now >= authority.validUntil ||
            authority.binding != consent.binding || consent.generation <= 0 ||
            !consent.enabled || consent.selectedSupportedCount <= 0 ||
            consent.intervalMinutes !in MIN_INTERVAL_MINUTES..MAX_INTERVAL_MINUTES)
            return null
        return JobSpec(JobTicket(consent.binding, consent.generation, consent.intervalMinutes))
    }

    /** The only owned OS job is JOB_ID. Read its exact persisted ticket under
     * the lifecycle lock. REPLACE_UNIQUE replaces that ID, not another job.
     * If OS enqueue fails, report failure and do not claim a scheduled state.
     * Reconcile on explicit opt-in, changed selection, expiry/revocation/logout,
     * and app start; never refresh a grant or manufacture consent.
     */
    fun reconcile(authority: CurrentAuthority?, consent: Consent?,
                  pending: JobTicket?, now: Long): Plan {
        val target = desired(authority, consent, now)
        return when {
            target == null -> Plan(if (pending == null) Action.NONE else Action.CANCEL)
            target.ticket == pending -> Plan(Action.KEEP, target)
            else -> Plan(Action.REPLACE_UNIQUE, target)
        }
    }

    /** Call on every OS start, before each actual public GET after its
     * existing IndependentMonitorRecord.claim() is durably saved, and again
     * INSIDE the authority/consent/registry lock immediately before committing
     * its result via IndependentMonitorRecord.complete(). The existing claim
     * also must be current, exact-case matched and within its own bounded lease.
     * Cancellation invalidates even a just-completed I/O. The scheduler does
     * not keep trying at OTP/CAPTCHA; existing core marks MANUAL_REQUIRED
     * and host pause until explicit permitted user resume.
     */
    fun canProceed(authority: CurrentAuthority?, consent: Consent?,
                   ticket: JobTicket, constraints: Constraints,
                   cancelled: Boolean, now: Long): Boolean =
        !cancelled && constraints.userUnlocked && constraints.networkConnected &&
            constraints.batteryNotLow && constraints.storageNotLow &&
            desired(authority, consent, now)?.ticket == ticket

    enum class Coverage { NO_CONFIRMED_RESULT, STALE, VERIFIED_AT }
    /** UI may show last VERIFIED observation only for the same current local
     * identity; pass its actual checkedAt (not a job start or transport success).
     * No scope means no observation visible; a separate authorised repository
     * controls retention and access. Offline or delayed uses a stale label.
     */
    fun coverage(authority: CurrentAuthority?, consent: Consent?,
                 observedBinding: String?, observedGeneration: Long?, verifiedAt: Long?,
                 online: Boolean, now: Long): Coverage {
        val ticket = desired(authority, consent, now)?.ticket
            ?: return Coverage.NO_CONFIRMED_RESULT
        if (verifiedAt == null || verifiedAt !in 1..now ||
            observedBinding != ticket.binding || observedGeneration != ticket.generation) return Coverage.NO_CONFIRMED_RESULT
        return if (!online || now - verifiedAt >= ticket.intervalMinutes * 60L)
            Coverage.STALE else Coverage.VERIFIED_AT
    }
}
