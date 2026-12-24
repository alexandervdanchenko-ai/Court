package ru.danchenko.courtmonitor.core

import java.net.URI
import java.util.Locale

/** Account-issued ps1_ reader grant only. Never accepts a firm PairInfo or personal LAN code. */
class CommercialReaderGrant private constructor(private val pair: PersonalReaderPair) {
    override fun toString() = "CommercialReaderGrant(redacted)"

    fun read(previous: PersonalReaderCursor?, transport: HttpTransport? = null,
             completionClock: () -> Long = { System.currentTimeMillis() / 1000 }): PersonalReaderResult {
        val result = PersonalReaderProtocol.fetch(pair, previous, transport, publicDetails = false,
            completionClock = completionClock)
        if (result.localOnly || result.pairingCode != null || result.snapshot?.cases?.any {
                it.caseRef != null || it.publicUrl != null || it.uid != null || it.details != null
            } == true) throw PersonalReadException(PersonalReadKind.INVALID_RESPONSE)
        return result
    }

    companion object {
        /** The actual app passes immutable, signed-build constants. No preferences, URL entry or intent extras. */
        fun available(enabled: Boolean, trustedOrigin: String): Boolean {
            if (!enabled || trustedOrigin.length !in 10..256 ||
                !trustedOrigin.matches(Regex("https://[A-Za-z0-9.-]+(?::[0-9]{1,5})?/?"))) return false
            return try {
                val uri = URI(trustedOrigin)
                val host = uri.host?.lowercase(Locale.ROOT) ?: return false
                val labels = host.split('.')
                uri.scheme == "https" && uri.userInfo == null && uri.query == null && uri.fragment == null &&
                    uri.path in listOf("", "/") && (uri.port == -1 || uri.port in 1..65535) &&
                    labels.size >= 2 && labels.last().any { it in 'a'..'z' } &&
                    labels.all { it.matches(Regex("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")) } &&
                    !host.endsWith(".local") && !host.endsWith(".localhost")
            } catch (_: Exception) { false }
        }

        fun admit(enabled: Boolean, trustedOrigin: String, code: String): CommercialReaderGrant {
            if (!available(enabled, trustedOrigin)) throw PersonalReadException(PersonalReadKind.INVALID_PAIR)
            val pair = PersonalReaderPair.parse(code, trustedOrigin)
            if (pair.isLan || !pair.token.startsWith("ps1_")) throw PersonalReadException(PersonalReadKind.INVALID_PAIR)
            return CommercialReaderGrant(pair)
        }
    }
}

/** A renderer may show only currently authorized v3 facts; the UI discards the result on expiry, error or pause. */
enum class CommercialReaderDisplay { HIDDEN, NO_SNAPSHOT, CURRENT, STALE }
object CommercialReaderDisplayPolicy {
    fun state(result: PersonalReaderResult?, now: Long): CommercialReaderDisplay {
        if (result == null || result.localOnly || result.pairingCode != null ||
            !PersonalReaderDisplayPolicy.accessCurrent(result.access, now)) return CommercialReaderDisplay.HIDDEN
        val snapshot = result.snapshot ?: return CommercialReaderDisplay.NO_SNAPSHOT
        if (snapshot.cases.any { it.caseRef != null || it.publicUrl != null || it.uid != null || it.details != null })
            return CommercialReaderDisplay.HIDDEN
        return if (PersonalReaderDisplayPolicy.snapshotStale(snapshot, now)) CommercialReaderDisplay.STALE
            else CommercialReaderDisplay.CURRENT
    }
}
