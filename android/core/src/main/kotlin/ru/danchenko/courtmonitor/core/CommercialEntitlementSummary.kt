package ru.danchenko.courtmonitor.core

import java.time.Instant

/** Read-only projection of the existing signed gate, never an authorization decision. */
enum class CommercialEntitlementStatus { UNPAIRED, REFRESH_REQUIRED, ACTIVE, GRACE, VIEW_ONLY, LOCKED }

data class CommercialEntitlementSummary(
    val status: CommercialEntitlementStatus,
    val paidUntil: Instant? = null,
) {
    companion object {
        fun from(state: PairingState?, now: Instant): CommercialEntitlementSummary {
            if (state?.isPaired != true) return CommercialEntitlementSummary(CommercialEntitlementStatus.UNPAIRED)
            val access = try {
                state.access(now)
            } catch (_: ChannelException) {
                return CommercialEntitlementSummary(CommercialEntitlementStatus.REFRESH_REQUIRED)
            }
            val until = access.license.paidUntil
            val status = when {
                access.allows(AccessOperation.SYNC, now) && until != null && now.isAfter(until) ->
                    CommercialEntitlementStatus.GRACE
                access.allows(AccessOperation.SYNC, now) -> CommercialEntitlementStatus.ACTIVE
                access.allows(AccessOperation.VIEW, now) -> CommercialEntitlementStatus.VIEW_ONLY
                else -> CommercialEntitlementStatus.LOCKED
            }
            return CommercialEntitlementSummary(status, until)
        }
    }
}
