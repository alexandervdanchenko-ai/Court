package ru.danchenko.courtmonitor.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable
internal data class SyncProgressData(
    val v: Int,
    @SerialName("high_water") val highWater: Map<String, Long>,
    @SerialName("wifi_after") val wifiAfter: Map<String, Long>,
)

/** Курсоры продвигает только вызывающий код после фактического применения валидного v2-снимка. */
class SyncProgressStore(private val storage: BlobStorage) {
    private var state: SyncProgressData = readState()

    @Synchronized fun highWater(nodeId: String): Long = state.highWater[nodeId] ?: 0
    @Synchronized fun wifiAfter(nodeId: String): Long = state.wifiAfter[nodeId] ?: 0
    @Synchronized fun highWater(): Map<String, Long> = state.highWater.toMap()
    @Synchronized fun wifiAfter(): Map<String, Long> = state.wifiAfter.toMap()

    /** Возвращает false без записи для равного/меньшего снимка этого же автора. */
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
            val decoded = PersistentJson.json.decodeFromString(SyncProgressData.serializer(), String(blob, Charsets.UTF_8))
            validate(decoded)
            if (!blob.contentEquals(encode(decoded))) throw CoreException.badData("неканонические курсоры")
            return decoded
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("курсоры синхронизации повреждены")
        }
    }

    private fun persist(updated: SyncProgressData) {
        try {
            storage.write(encode(updated))
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("сохранение курсоров синхронизации")
        }
    }

    private fun encode(value: SyncProgressData): ByteArray {
        validate(value)
        return PersistentJson.bytes(PersistentJson.json.encodeToJsonElement(SyncProgressData.serializer(), value))
            .also { if (it.size > MAX_STATE_BYTES) throw CoreException.badData("размер курсоров") }
    }

    private fun validate(value: SyncProgressData) {
        val validHighWater = value.highWater.all { (node, sequence) -> PairInfo.validNode(node) && sequence > 0 }
        val validWifi = value.wifiAfter.all { (node, sequence) ->
            PairInfo.validNode(node) && sequence > 0 && sequence <= (value.highWater[node] ?: 0)
        }
        if (value.v != VERSION || !validHighWater || !validWifi) {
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
        const val MAX_STATE_BYTES = 64 * 1024
    }
}
