package ru.danchenko.courtmonitor.core

/** Synthetic-only presentation seam. The fixture caller models an already confirmed
 * v4/v5 LAN association; this is NOT a commercial entitlement, protocol or reader.
 * No anonymous v3 row is accepted; no transport, local DB, document or notes access. */
internal object ScopedPublicPresentationFixture {
    internal class Hearing(
        val date: String, val time: String?, val type: String?, val room: String?,
        val checkedAt: Long
    ) { override fun toString() = "SyntheticHearing(redacted)" }
    internal class Parties(
        val plaintiffs: List<String>, val defendants: List<String>, val checkedAt: Long
    ) { override fun toString() = "SyntheticParties(redacted)" }
    internal class View(
        val number: String, val court: String, val instance: String, val publicUrl: String,
        val hearing: Hearing?, val parties: Parties?
    ) { override fun toString() = "SyntheticPublicPresentation(redacted)" }

    /**
     * Only the exact scoped PC association plus the current independent local
     * candidate are used. The PC reference and phone's derived reference are
     * intentionally different and never compared as if interchangeable.
     * Snapshot time is not court-check evidence. No v5 details are reused.
     */
    fun project(registry: LocalCaseRegistry, recordId: String, binding: String,
                snapshot: PersonalReaderSnapshot, selectedPcRef: String,
                monitor: IndependentMonitorRecord, now: Long): View? {
        return runCatching {
        if (now !in 1L..4_102_444_800L || !PublicMonitorLink.validRef(binding) ||
            !PublicMonitorLink.validRef(selectedPcRef) ||
            snapshot.generated !in (now-PersonalReaderDisplayPolicy.STALE_AFTER_SECONDS).coerceAtLeast(1L)..now)
            return null
        registry.validated(); monitor.validated()
        if (registry.registryId != monitor.registryId) return null
        val row = registry.find(recordId)?.takeIf { it.stage == LocalCaseStage.ACTIVE } ?: return null
        val pc = row.pc?.takeIf { !it.identityConflict && it.binding == binding &&
            it.caseRef == selectedPcRef && it.generated == snapshot.generated } ?: return null
        val source = snapshot.cases.singleOrNull { it.caseRef == pc.caseRef } ?: return null
        val candidate = registry.monitorCandidate(recordId) ?: return null
        val url = source.publicUrl ?: return null
        val uid = source.uid?.takeIf(PublicMonitorLink::validUid) ?: return null
        // Explicit per-proceeding MGS card only; a KAD card UUID is not an
        // instance identity. Do not equate pasted aliases or alternate paths.
        if (PublicCourtMonitor.canonicalUrl(url)?.toString() != url ||
            !SharedLinkPageReceiver.canonicalWireLink(url) || !PublicCourtMonitor.support(candidate) ||
            snapshot.cases.count { publicIdentity(it.publicUrl) == publicIdentity(url) } != 1 ||
            candidate.publicUrl != url || candidate.uid != uid || source.number != candidate.number ||
            source.courtName != candidate.courtName || source.instance != candidate.instance ||
            candidate.caseRef == null || candidate.caseRef == pc.caseRef) return null
        fun empty() = View(candidate.number,candidate.courtName,candidate.instance,url,null,null)
        val finding = monitor.finding(candidate) ?: return empty()
        val obs = finding.observation ?: return empty()
        // Last-known cache after failure/pending claim is not a new verification.
        if (finding.identityConflict || finding.lastAttempt != obs.checkedAt ||
            finding.lastError != null || monitor.schedule.active?.ref == candidate.caseRef ||
            obs.caseRef != candidate.caseRef || obs.publicUrl != url || obs.uid != uid ||
            obs.checkedAt !in (now-PersonalReaderDisplayPolicy.STALE_AFTER_SECONDS).coerceAtLeast(1L)..now)
            return empty()

        val projected = IndependentCalendarProjection.confirmedHearing(candidate,obs)?.case?.details
        // Require unique explicit typed source hearing, not a legacy invented
        // label or a similar event on the same calendar day.
        val event = projected?.let { d -> obs.events.singleOrNull {
            it.date == d.hearingDate && it.time == d.hearingTime && it.hearingType != null
        } }
        val hearing = if (projected != null && event != null && projected.hearingDate != null &&
            event.hearingType == projected.hearingType) {
            val validated = projected.validated()
            Hearing(requireNotNull(validated.hearingDate),validated.hearingTime,
                validated.hearingType.takeUnless { it == "unknown" },
                validated.room.takeIf { it.isNotBlank() },obs.checkedAt)
        } else null
        // A retained prior independently dated public party block is not
        // evidence of current roles. No completeness or missing roles inferred.
        val parties = obs.mgsParties?.takeIf { it.checkedAt == obs.checkedAt }?.validated()?.let {
            Parties(it.plaintiffs.toList(),it.defendants.toList(),it.checkedAt)
        }
        View(candidate.number,candidate.courtName,candidate.instance,url,hearing,parties)
        }.getOrNull()
    }
}
