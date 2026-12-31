package ru.danchenko.courtmonitor.core

import java.time.Instant

/**
 * Синхронный прикладной flow первичной relay-активации и обновления подписанного доступа.
 * Сканирование QR, one-time Wi-Fi pairing и UI остаются за пределами этого класса.
 */
class RelayActivationFlow(
    private val store: EncryptedPairingStore,
    private val clock: () -> Instant = { Instant.now() },
    private val clientFactory: (PairingState) -> RelayClient = { RelayClient(it) },
) {
    /** До сети создаётся только техническая идентичность; pairing и доступ записываются вместе после проверки ответа. */
    @Synchronized
    fun activate(pair: PairInfo, wifiPairToken: String? = null): PairingState {
        val now = clock()
        val current = store.loadOrCreate()
        if (current.isPaired) throw CoreException.badData("повторная активация без сброса канальных состояний")
        val candidate = current.withPairing(pair, wifiPairToken)
        val access = clientFactory(candidate).activate(now)
        return store.saveActivatedPairing(pair, wifiPairToken, access, now)
    }

    /** Refresh не создаёт pairing и атомарно заменяет license/role только после проверки нового ответа. */
    @Synchronized
    fun refresh(): PairingState {
        val now = clock()
        val current = store.load() ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
        val access = clientFactory(current).refreshLicense(now)
        return store.saveAccess(access, now, expectedPairing = current)
    }

    fun accessGate(): AccessGate = SignedAccessGate(store, clock)
}
