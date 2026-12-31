package ru.danchenko.courtmonitor.core

/** Unbound non-sensitive interval preference, NOT authority, consent or job ticket.
 * A future host must ask for separate explicit selection/consent before scheduling.
 */
object CommercialMonitorIntervalPreference {
    fun parse(text: String): Int? =
        text.trim().takeIf { it.length in 1..4 && it.all { c -> c in '0'..'9' } }
            ?.toIntOrNull()?.takeIf(::isValid)
    fun isValid(value: Int): Boolean = value in CommercialIndependentMonitorGate.MIN_INTERVAL_MINUTES..
        CommercialIndependentMonitorGate.MAX_INTERVAL_MINUTES
}
