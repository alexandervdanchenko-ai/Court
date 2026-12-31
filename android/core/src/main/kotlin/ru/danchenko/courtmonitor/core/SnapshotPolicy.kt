package ru.danchenko.courtmonitor.core

import kotlinx.serialization.Serializable

/** Доверенная позиция получена только из расшифрованного v2-снимка, не из transport seq. */
@Serializable
data class SnapshotStamp(val nodeId: String, val sequence: Long, val generatedUtc: Long)

object SnapshotPolicy {
    fun stamp(snapshot: MobileSnapshot, envelopeNode: String): SnapshotStamp {
        val sequence = snapshot.snapshotSeq
        val generated = snapshot.generatedUtc
        if (snapshot.v != 2 || !PairInfo.validNode(envelopeNode) || snapshot.node != envelopeNode ||
            sequence == null || sequence <= 0 || generated == null || generated <= 0
        ) throw CoreException.badData("недействительный v2-снимок")
        return SnapshotStamp(envelopeNode, sequence, generated)
    }

    fun admits(candidate: SnapshotStamp, highWater: Long?): Boolean = candidate.sequence > (highWater ?: 0)

    fun preferred(candidate: SnapshotStamp, current: SnapshotStamp): Boolean {
        if (candidate.nodeId == current.nodeId) {
            if (candidate.sequence != current.sequence) return candidate.sequence > current.sequence
            return candidate.generatedUtc > current.generatedUtc
        }
        return candidate.generatedUtc > current.generatedUtc
    }
}

/** Сетевой ACK не подтверждает применение: overlay удаляется только после действительного v2-снимка ПК. */
object PendingPolicy {
    fun shouldPruneEdit(snapshot: MobileSnapshot, stamp: SnapshotStamp?, node: String, q: Long): Boolean {
        if (q <= 0 || !validStamp(snapshot, stamp)) return false
        return snapshot.relayPeers?.get(node)?.let { q <= it } == true
    }

    fun shouldPruneCommand(snapshot: MobileSnapshot, stamp: SnapshotStamp?, commandId: String): Boolean =
        validStamp(snapshot, stamp) && snapshot.commands?.any { it.g == commandId } == true

    private fun validStamp(snapshot: MobileSnapshot, stamp: SnapshotStamp?): Boolean {
        val node = snapshot.node ?: return false
        if (stamp == null) return false
        return try {
            SnapshotPolicy.stamp(snapshot, node) == stamp
        } catch (_: CoreException) {
            false
        }
    }
}
