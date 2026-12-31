package ru.danchenko.courtmonitor

import android.os.PersistableBundle
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.JobTicket

/** Strict same extras schema used by owned-job readback and service admission.
 * No raw account, bearer, court URL, case data or work instruction in extras. */
internal object CommercialIndependentMonitorJobTicketCodec {
    private const val KEY_BINDING="commercial_scope_v1"
    private const val KEY_GENERATION="commercial_consent_generation_v1"
    private const val KEY_INTERVAL="commercial_interval_minutes_v1"
    private val digest=Regex("[0-9a-f]{64}")
    private fun valid(ticket:JobTicket):Boolean =
        digest.matches(ticket.binding) && ticket.generation>0 &&
            ticket.intervalMinutes in CommercialIndependentMonitorGate.MIN_INTERVAL_MINUTES..
                CommercialIndependentMonitorGate.MAX_INTERVAL_MINUTES

    fun encode(ticket:JobTicket):PersistableBundle? {
        if(!valid(ticket))return null
        return PersistableBundle().apply {
            putString(KEY_BINDING,ticket.binding)
            putLong(KEY_GENERATION,ticket.generation)
            putInt(KEY_INTERVAL,ticket.intervalMinutes)
        }
    }

    fun decode(extras:PersistableBundle):JobTicket? = try {
        if(extras.keySet()!=setOf(KEY_BINDING,KEY_GENERATION,KEY_INTERVAL)) null
        else extras.getString(KEY_BINDING)?.let { scope ->
            JobTicket(scope,extras.getLong(KEY_GENERATION,-1),extras.getInt(KEY_INTERVAL,-1))
                .takeIf(::valid)
        }
    } catch(_:Exception){null}
}
