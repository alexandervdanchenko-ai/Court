package ru.danchenko.courtmonitor

import android.content.Context
import android.util.AtomicFile
import java.io.File
import ru.danchenko.courtmonitor.core.CoreException
import ru.danchenko.courtmonitor.core.PairInfo
import ru.danchenko.courtmonitor.core.PendingOverlayStore
import ru.danchenko.courtmonitor.core.RelayOutbox
import ru.danchenko.courtmonitor.core.SyncKey
import ru.danchenko.courtmonitor.core.SyncProgressStore

/** Очередь и курсоры не попадают в Auto Backup и не разделяются между разными авторами. */
object AndroidSyncStoreFactory {
    fun outbox(context: Context, nodeId: String): RelayOutbox {
        val root = context.applicationContext.noBackupFilesDir
        return createOutboxAt(File(root, "sync/$nodeId/outbox-v1.json"), nodeId)
    }

    fun progress(context: Context, nodeId: String, key: SyncKey): SyncProgressStore {
        if (!PairInfo.validNode(nodeId)) throw CoreException.badData("идентификатор узла progress")
        val root = context.applicationContext.noBackupFilesDir
        return createProgressAt(File(root, "sync/$nodeId/progress-v1.json"), key)
    }

    fun pending(context: Context, nodeId: String, key: SyncKey): PendingOverlayStore {
        val root = context.applicationContext.noBackupFilesDir
        return createPendingAt(File(root, "sync/$nodeId/pending-v1.json"), nodeId, key)
    }

    internal fun createOutboxAt(file: File, nodeId: String): RelayOutbox = RelayOutbox(
        AtomicFileBlobStorage(AtomicFile(file), RelayOutbox.MAX_STATE_BYTES),
        nodeId,
    )

    internal fun createProgressAt(file: File, key: SyncKey? = null): SyncProgressStore = SyncProgressStore(
        AtomicFileBlobStorage(AtomicFile(file), SyncProgressStore.MAX_STATE_BYTES), key,
    )

    internal fun createPendingAt(file: File, nodeId: String, key: SyncKey): PendingOverlayStore =
        PendingOverlayStore(
            AtomicFileBlobStorage(AtomicFile(file), PendingOverlayStore.MAX_STATE_BYTES), nodeId, key,
        )
}
