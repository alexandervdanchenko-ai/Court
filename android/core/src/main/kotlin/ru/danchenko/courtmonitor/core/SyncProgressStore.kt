package ru.danchenko.courtmonitor.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
internal data class AppliedSnapshotData(
    val snapshot: MobileSnapshot,
    val stamp: SnapshotStamp,
)

@Serializable
internal data class SyncProgressData(
    val v: Int,
    @SerialName("high_water") val highWater: Map<String, Long>,
    @SerialName("wifi_after") val wifiAfter: Map<String, Long>,
    val applied: AppliedSnapshotData? = null,
)

/**
 * Применённый снимок и курсоры заменяются одной атомарной записью. Для снимка key обязателен:
 * на Android весь state (включая юридические payload) шифруется firm key, а blob лежит в noBackupFilesDir.
 */
class SyncProgressStore(
    private val storage: BlobStorage,
    private val key: SyncKey? = null,
) {
    private var state: SyncProgressData = readState()

    @Synchronized fun highWater(nodeId: String): Long = state.highWater[nodeId] ?: 0
    @Synchronized fun wifiAfter(nodeId: String): Long = state.wifiAfter[nodeId] ?: 0
    @Synchronized fun highWater(): Map<String, Long> = state.highWater.toMap()
    @Synchronized fun wifiAfter(): Map<String, Long> = state.wifiAfter.toMap()

    @Synchronized
    fun applied(): VerifiedSnapshot? = state.applied?.let {
        VerifiedSnapshot(it.snapshot, it.stamp)
    }

    /**
     * Применяет только более новый v2 автора и freshest среди авторов. Снимок и оба cursor
     * попадают в один blob; сбой записи оставляет прежние снимок и позиции.
     */
    @Synchronized
    fun apply(snapshot: MobileSnapshot, viaWifi: Boolean = false): Boolean {
        val author = snapshot.node ?: throw CoreException.badData("автор v2-снимка")
        val stamp = SnapshotPolicy.stamp(snapshot, author)
        if (!SnapshotPolicy.admits(stamp, state.highWater[author])) return false
        val current = state.applied?.stamp
        if (current != null && !SnapshotPolicy.preferred(stamp, current)) return false
        val updated = state.copy(
            highWater = state.highWater + (author to stamp.sequence),
            wifiAfter = if (viaWifi) state.wifiAfter + (author to stamp.sequence) else state.wifiAfter,
            applied = AppliedSnapshotData(snapshot, stamp),
        )
        persist(updated)
        state = updated
        return true
    }

    /** Низкоуровневый API прежнего autonomous-среза; coordinator использует apply(snapshot). */
    @Synchronized
    fun recordApplied(stamp: SnapshotStamp, viaWifi: Boolean = false): Boolean {
        validateStamp(stamp)
        val current = state.highWater[stamp.nodeId] ?: 0
        if (stamp.sequence <= current) return false
        val updated = state.copy(
            highWater = state.highWater + (stamp.nodeId to stamp.sequence),
            wifiAfter = if (viaWifi) state.wifiAfter + (stamp.nodeId to stamp.sequence) else state.wifiAfter,
        )
        persist(updated)
        state = updated
        return true
    }

    private fun readState(): SyncProgressData {
        try {
            val blob = storage.read() ?: return SyncProgressData(VERSION, emptyMap(), emptyMap())
            if (blob.isEmpty() || blob.size > MAX_STATE_BYTES) throw CoreException.badData("размер курсоров")
            val plaintext = key?.open(blob) ?: blob
            if (plaintext.size > MAX_PLAINTEXT_BYTES) throw CoreException.badData("размер применённого state")
            val decoded = PersistentJson.json.decodeFromString(SyncProgressData.serializer(), String(plaintext, Charsets.UTF_8))
            validate(decoded)
            if (!plaintext.contentEquals(encode(decoded))) throw CoreException.badData("неканонические курсоры")
            return decoded
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("курсоры синхронизации повреждены")
        }
    }

    private fun persist(updated: SyncProgressData) {
        try {
            val plaintext = encode(updated)
            val blob = key?.seal(plaintext) ?: plaintext
            if (blob.size > MAX_STATE_BYTES) throw CoreException.badData("размер применённого state")
            storage.write(blob)
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("сохранение курсоров синхронизации")
        }
    }

    private fun encode(value: SyncProgressData): ByteArray {
        validate(value)
        return PersistentJson.bytes(PersistentJson.json.encodeToJsonElement(SyncProgressData.serializer(), value))
            .also { if (it.size > MAX_PLAINTEXT_BYTES) throw CoreException.badData("размер применённого state") }
    }

    private fun validate(value: SyncProgressData) {
        val validHighWater = value.highWater.all { (node, sequence) -> PairInfo.validNode(node) && sequence > 0 }
        val validWifi = value.wifiAfter.all { (node, sequence) ->
            PairInfo.validNode(node) && sequence > 0 && sequence <= (value.highWater[node] ?: 0)
        }
        val validApplied = value.applied?.let { applied ->
            if (key == null) return@let false
            try {
                val actual = SnapshotPolicy.stamp(applied.snapshot, applied.stamp.nodeId)
                actual == applied.stamp && applied.stamp.sequence <= (value.highWater[applied.stamp.nodeId] ?: 0)
            } catch (_: CoreException) {
                false
            }
        } ?: true
        if (value.v != VERSION || !validHighWater || !validWifi || !validApplied) {
            throw CoreException.badData("курсоры синхронизации повреждены")
        }
    }

    private fun validateStamp(stamp: SnapshotStamp) {
        if (!PairInfo.validNode(stamp.nodeId) || stamp.sequence <= 0 || stamp.generatedUtc <= 0) {
            throw CoreException.badData("недействительная позиция снимка")
        }
    }

    companion object {
        const val VERSION = 1
        const val MAX_PLAINTEXT_BYTES = MobileCrypto.MAX_PLAINTEXT_BYTES
        const val MAX_STATE_BYTES = MAX_PLAINTEXT_BYTES + 1024
    }
}
