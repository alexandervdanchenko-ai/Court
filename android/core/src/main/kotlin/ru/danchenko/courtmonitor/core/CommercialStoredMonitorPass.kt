package ru.danchenko.courtmonitor.core

import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Consent
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.CurrentAuthority
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.Constraints

/**
 * Concrete commercial worker persistence adapter using the existing encrypted,
 * atomic local registry and monitor record stores. These MUST be dedicated
 * commercial stores, not the personal/paired preview stores.
 *
 * The application must supply the same lifecycle lock used for account/logout,
 * registry writes, durable consent and scheduling. Admission must be produced
 * by an independently verified live account/device provider plus durable
 * explicit selection; this class does not issue authorization or consent, and
 * never creates an empty record on missing/corrupt state. No provider is
 * installed in the current release app.
 */
class CommercialStoredMonitorPass(
    private val lifecycleLock: Any,
    private val registryStore: EncryptedLocalCaseRegistryStore,
    private val monitorStore: EncryptedIndependentMonitorStore,
    private val admitted: () -> LocalAdmission?,
    private val now: () -> Long,
) : CommercialMonitorPassStore {
    /** Internal already-verified context. No account IDs, tokens, court data
     * or credentials in the scope itself. Registry identifiers must come from
     * the same trusted local state, not the job extras or a PC snapshot. */
    data class LocalAdmission(
        val authority: CurrentAuthority,
        val consent: Consent,
        val constraints: Constraints,
        val registryId: String,
        val registryGeneration: Long,
        val selectedLocalIds: Set<String>,
    ) {
        override fun toString() = "LocalAdmission(redacted)"
    }

    private fun read(): CommercialMonitorPassSnapshot? {
        check(Thread.holdsLock(lifecycleLock))
        val admission = admitted() ?: return null
        val ids = admission.selectedLocalIds.toSet()
        if (ids.isEmpty() || ids.size != admission.consent.selectedSupportedCount ||
            CommercialIndependentMonitorGate.desired(admission.authority,admission.consent,now())==null) return null
        val registry=registryStore.load() ?:return null
        if(registry.registryId!=admission.registryId || registry.generation!=admission.registryGeneration)return null
        // Only explicitly selected active local rows. Never pull PC imports,
        // personal notes, titles, document data, or display-only hearing text.
        val local=registry.active().filter { it.id in ids && it.pc==null }
        if(local.size!=ids.size)return null
        val candidates=local.map { registry.monitorCandidate(it.id) ?:return null }
        if(candidates.any { it.details!=null || it.nextHearing.isNotEmpty() || !PublicCourtMonitor.support(it) })return null
        val record=monitorStore.load() ?:return null
        if(record.registryId!=registry.registryId || !matches(record,admission.consent,candidates))return null
        return CommercialMonitorPassSnapshot(admission.authority,admission.consent,admission.constraints,
            registry.registryId,record,candidates)
    }

    private fun matches(record:IndependentMonitorRecord,consent:Consent,cases:List<PersonalReaderCase>):Boolean {
        if(!record.schedule.enabled || record.schedule.intervalMinutes!=consent.intervalMinutes)return false
        val selected=record.schedule.entries.values.filterNot { it.manualOnly }.map { it.ref }.toSet()
        return selected==cases.mapNotNull{it.caseRef}.toSet() &&
            cases.size==selected.size && cases.all{IndependentMonitorPolicy.selected(record.schedule,it)}
    }

    override fun <T> transaction(action: CommercialMonitorPassTransaction.() -> T): T = synchronized(lifecycleLock) {
        val tx=object:CommercialMonitorPassTransaction {
            var active=true
            private fun assertActive()=check(active && Thread.holdsLock(lifecycleLock))
            override fun current():CommercialMonitorPassSnapshot? {
                assertActive()
                return read()
            }
            override fun save(expected:IndependentMonitorRecord,updated:IndependentMonitorRecord,
                              stillCurrent:()->Boolean):Boolean {
                assertActive()
                val before=read() ?:return false
                if(before.record!=expected || updated.registryId!=before.registryId ||
                    !matches(updated,before.consent,before.publicCandidates))return false
                // Re-read after the caller's final cancellation/admission test.
                // All legitimate mutators must hold this same lifecycle lock.
                // An already admitted atomic write may complete after a later
                // OS cancellation; no subsequent work can then be admitted.
                if(!stillCurrent() || read()!=before)return false
                return try {
                    monitorStore.save(updated)
                    true
                }catch(_:IndependentMonitorStoreException){false}
            }
        }
        try { tx.action() } finally { tx.active=false }
    }
}
