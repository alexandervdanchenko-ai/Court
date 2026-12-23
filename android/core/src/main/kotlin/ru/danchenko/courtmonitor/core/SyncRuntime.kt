package ru.danchenko.courtmonitor.core

import java.time.Instant

/**
 * Композиция persistent stores, каналов и единой точки доступа для одного pairing.
 * Runtime не переживает reset/re-pairing: provider заново читает state перед каждой операцией.
 */
class SyncRuntime private constructor(
    private val coordinator: SyncCoordinator,
    private val relayClient: RelayClient?,
    private val wifiChannel: WifiChannel?,
) {
    fun current(): VerifiedSnapshot? = coordinator.current()

    /** Отсутствие relay не вызывает скрытый переход на Wi-Fi или другой транспорт. */
    fun relay(): SyncPass = coordinator.relay(
        relayClient ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED),
    )

    /** Отсутствие Wi-Fi не вызывает скрытый переход на relay или другой транспорт. */
    fun wifi(): SyncPass = coordinator.wifi(
        wifiChannel ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED),
    )

    companion object {
        fun create(
            store: EncryptedPairingStore,
            expected: PairingState,
            outbox: RelayOutbox,
            progress: SyncProgressStore,
            pending: PendingOverlayStore,
            relayClient: RelayClient? = null,
            wifiChannel: WifiChannel? = null,
            clock: () -> Instant = { Instant.now() },
        ): SyncRuntime {
            if (!expected.isPaired || outbox.nodeId != expected.nodeId) {
                throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
            }
            val access = SignedAccessGate({
                store.load()?.takeIf { current -> current.samePairing(expected) }
            }, clock)
            val coordinator = SyncCoordinator(outbox, progress, access, pending)
            return SyncRuntime(coordinator, relayClient, wifiChannel)
        }
    }
}
