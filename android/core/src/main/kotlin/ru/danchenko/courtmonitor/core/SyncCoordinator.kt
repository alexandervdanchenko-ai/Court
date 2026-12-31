package ru.danchenko.courtmonitor.core

class SyncPass(
    val applied: Boolean,
    val sent: Boolean,
    val current: VerifiedSnapshot?,
) {
    override fun toString(): String = "SyncPass(applied=$applied, sent=$sent)"
}

/**
 * Один последовательный read → apply → send проход. Никакого fallback между каналами:
 * 401/403/license lock нельзя скрыть или обойти сменой транспорта.
 */
class SyncCoordinator(
    private val outbox: RelayOutbox,
    private val progress: SyncProgressStore,
    private val access: AccessGate,
    private val pending: PendingOverlayStore,
) {
    @Synchronized
    fun current(): VerifiedSnapshot? {
        access.require(AccessOperation.VIEW)
        return recoverPending()?.let(pending::overlay)
    }

    /** Relay server_seq не смешивается с внутренним high-water; anti-rollback выполняется после расшифровки. */
    @Synchronized
    fun relay(client: RelayClient): SyncPass {
        access.require(AccessOperation.SYNC)
        recoverPending()
        val candidates = client.readSnapshots().map { VerifiedSnapshot(it.snapshot, it.stamp) }
        return pass(candidates, viaWifi = false) { client.sendNext(outbox) != null }
    }

    /** Wi-Fi after — внутренний snapshot_seq ПК, не relay cursor и не HTTP ACK. */
    @Synchronized
    fun wifi(client: WifiChannel): SyncPass {
        access.require(AccessOperation.SYNC)
        recoverPending()
        val snapshot = client.readSnapshot(progress.wifiAfter(client.pcNode))
        return pass(listOfNotNull(snapshot), viaWifi = true) { client.sendNext(outbox) != null }
    }

    private fun pass(
        candidates: List<VerifiedSnapshot>,
        viaWifi: Boolean,
        send: () -> Boolean,
    ): SyncPass {
        // Используем прежние high-water до конца выбора, чтобы не отбросить лучший снимок этой загрузки.
        val byAuthor = linkedMapOf<String, VerifiedSnapshot>()
        for (candidate in candidates) {
            val stamp = try {
                SnapshotPolicy.stamp(candidate.snapshot, candidate.stamp.nodeId)
            } catch (_: CoreException) {
                throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT)
            }
            if (stamp != candidate.stamp) throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT)
            if (!SnapshotPolicy.admits(stamp, progress.highWater(stamp.nodeId))) continue
            val existing = byAuthor[stamp.nodeId]
            if (existing == null || SnapshotPolicy.preferred(stamp, existing.stamp)) {
                byAuthor[stamp.nodeId] = candidate
            }
        }
        val selected = byAuthor.values.reduceOrNull { best, candidate ->
            if (SnapshotPolicy.preferred(candidate.stamp, best.stamp)) candidate else best
        }
        // Срок мог истечь во время сетевого чтения: повторяем проверку перед apply и непосредственно перед send.
        access.require(AccessOperation.SYNC)
        val applied = selected?.let { progress.apply(it.snapshot, viaWifi) } == true
        val base = progress.applied()
        base?.let(pending::prune)
        access.require(AccessOperation.SYNC)
        // Если ACK/storage упадёт, применённый снимок уже восстанавливаем, а packet retry остаётся прежним.
        val sent = send()
        return SyncPass(applied, sent, base?.let(pending::overlay))
    }

    private fun recoverPending(): VerifiedSnapshot? {
        pending.reconcile(outbox.entries())
        val base = progress.applied()
        base?.let(pending::prune)
        return base
    }
}
