package ru.danchenko.courtmonitor

import android.content.Context
import ru.danchenko.courtmonitor.core.ChannelErrorKind
import ru.danchenko.courtmonitor.core.ChannelException
import ru.danchenko.courtmonitor.core.EncryptedPairingStore
import ru.danchenko.courtmonitor.core.PairingState
import ru.danchenko.courtmonitor.core.RelayClient
import ru.danchenko.courtmonitor.core.SyncRuntime
import ru.danchenko.courtmonitor.core.WifiChannel

/** Все канальные состояния создаются заново в namespace текущего node_id. */
object AndroidSyncRuntimeFactory {
    fun create(context: Context, store: EncryptedPairingStore, state: PairingState): SyncRuntime {
        val app = context.applicationContext
        val key = state.firmKey() ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
        return SyncRuntime.create(
            store = store,
            expected = state,
            outbox = AndroidSyncStoreFactory.outbox(app, state.nodeId),
            progress = AndroidSyncStoreFactory.progress(app, state.nodeId, key),
            pending = AndroidSyncStoreFactory.pending(app, state.nodeId, key),
            relayClient = if (state.relay == null) null else RelayClient(state),
            wifiChannel = if (state.wifi == null) null else WifiChannel(state),
        )
    }
}
