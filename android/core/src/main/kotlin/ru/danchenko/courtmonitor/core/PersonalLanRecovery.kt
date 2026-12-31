package ru.danchenko.courtmonitor.core

/**
 * In-memory recovery for an already authenticated foreground LAN session.
 * The retry never extends the server grant or authorizes displaying a snapshot.
 * Activity lifecycle cancels its pending callbacks; no endpoint discovery or persisted trust.
 */
class PersonalLanRecovery {
    private var ownerBinding:String?=null
    private var verifiedAt=0L
    private var wallDeadline=0L
    private var elapsedDeadline=0L
    private var failures=0

    @Synchronized fun clear() {
        ownerBinding=null
        verifiedAt=0
        wallDeadline=0
        elapsedDeadline=0
        failures=0
    }

    @Synchronized fun authenticated(binding:String?,access:PersonalReaderAccess,now:Long,elapsed:Long) {
        if(binding==null || !PersonalReaderDisplayPolicy.accessCurrent(access,now) || elapsed<0) {
            clear()
            return
        }
        // The desktop owner grant lasts at most two hours. Repeated snapshots
        // for the same binding may reduce, but never extend, that local ceiling.
        val wall=minOf(access.subscriptionUntil,now+7200)
        val monotonic=elapsed+(wall-now)*1000
        if(ownerBinding==binding) {
            if(now<verifiedAt || elapsed>=elapsedDeadline || now>=wallDeadline) {
                clear()
                return
            }
            wallDeadline=minOf(wallDeadline,wall)
            elapsedDeadline=minOf(elapsedDeadline,monotonic)
        } else {
            ownerBinding=binding
            wallDeadline=wall
            elapsedDeadline=monotonic
        }
        verifiedAt=now
        failures=0
    }

    @Synchronized fun currentBinding(now:Long,elapsed:Long):String? {
        if(now<verifiedAt || now>=wallDeadline || elapsed<0 || elapsed>=elapsedDeadline) {
            clear()
        }
        return ownerBinding
    }

    @Synchronized fun nextDelay(binding:String?,kind:PersonalReadKind?,diagnostic:PersonalReadDiagnostic?,
                                now:Long,elapsed:Long):Long? {
        if(binding==null || binding!=currentBinding(now,elapsed) ||
            kind!=PersonalReadKind.UNAVAILABLE || diagnostic !in setOf(
                PersonalReadDiagnostic.LAN_SNAPSHOT_NETWORK,
                PersonalReadDiagnostic.LAN_SNAPSHOT_TIMEOUT,
                PersonalReadDiagnostic.LAN_SNAPSHOT_RESPONSE)) {
            clear()
            return null
        }
        val delay=listOf(5_000L,10_000L,20_000L,45_000L)[failures.coerceAtMost(3)]
        failures=(failures+1).coerceAtMost(3)
        if(delay>=elapsedDeadline-elapsed || delay>=(wallDeadline-now)*1000) {
            clear()
            return null
        }
        return delay
    }
}
