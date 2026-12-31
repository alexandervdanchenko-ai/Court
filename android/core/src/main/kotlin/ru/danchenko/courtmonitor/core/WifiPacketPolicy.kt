package ru.danchenko.courtmonitor.core

import java.security.MessageDigest
import java.util.UUID
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

data class WifiSnapshotHeaders(val nodeId: String, val sequence: Long, val sha256: String) {
    fun validateCiphertext(data: ByteArray, maxBytes: Int = 64 * 1024 * 1024) {
        if (data.isEmpty() || data.size > maxBytes) throw ChannelException(ChannelErrorKind.TOO_LARGE)
        val digest = MessageDigest.getInstance("SHA-256").digest(data).toHex()
        if (!MessageDigest.isEqual(digest.toByteArray(), sha256.toByteArray())) {
            throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT)
        }
    }

    fun stamp(snapshot: MobileSnapshot, expectedNode: String): SnapshotStamp {
        if (nodeId != expectedNode) throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT)
        val stamped = try {
            SnapshotPolicy.stamp(snapshot, nodeId)
        } catch (_: CoreException) {
            throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT)
        }
        if (stamped.sequence != sequence) throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT)
        return stamped
    }

    companion object {
        fun from(headers: HttpResponse): WifiSnapshotHeaders {
            val node = headers.header("X-CourtMon-Node")
            val sequenceText = headers.header("X-CourtMon-Snapshot-Seq")
            val sha = headers.header("X-CourtMon-SHA256")?.lowercase()
            val sequence = sequenceText?.toLongOrNull()
            if (node == null || !PairInfo.validNode(node) || sequence == null || sequence <= 0 ||
                sequence.toString() != sequenceText || sha == null || PairInfo.validSpkiPin(sha) != sha
            ) throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT)
            return WifiSnapshotHeaders(node, sequence, sha)
        }
    }
}

sealed interface WifiSendResult {
    data class Journal(val entryId: String) : WifiSendResult
    data class Command(val commandId: String, val duplicate: Boolean) : WifiSendResult
}

/** Wi-Fi использует прежний packet/eid/key, но не переносит relay node_id/base_seq в trusted body. */
object WifiPacketPolicy {
    fun journalBody(packet: RelayPacket): ByteArray {
        if (packet.kind != RelayPacketKind.JOURNAL || packet.entry.commandId != null || packet.entry.q <= 0 ||
            !validUuid(packet.id) || !validUuid(packet.entry.eid) || packet.idempotencyKey != packet.id ||
            packet.entry.data.isEmpty() || sealedSize(packet.entry.data) > RelayOutbox.MAX_JOURNAL_ENTRY_BYTES
        ) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        return PersistentJson.bytes(buildJsonObject {
            putJsonArray("entries") {
                addJsonObject {
                    put("entry_id", packet.entry.eid)
                    put("data", packet.entry.data)
                }
            }
        })
    }

    fun commandBody(packet: RelayPacket): ByteArray {
        val commandId = packet.entry.commandId
        if (packet.kind != RelayPacketKind.COMMAND || commandId == null || packet.entry.q != 0L ||
            !validUuid(packet.entry.eid) || !RelayOutbox.validCommandId(commandId) ||
            packet.idempotencyKey != commandId || packet.entry.data.isEmpty() ||
            sealedSize(packet.entry.data) > RelayOutbox.MAX_COMMAND_BYTES
        ) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        return PersistentJson.bytes(buildJsonObject {
            put("command_id", commandId)
            put("entry", packet.entry.data)
        })
    }

    fun journalResult(body: ByteArray, packet: RelayPacket): WifiSendResult.Journal {
        if (packet.kind != RelayPacketKind.JOURNAL) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        val response = NetworkHttp.decode(body, WifiJournalResponse.serializer())
        val allIds = response.accepted + response.duplicates
        if (allIds.size != 1 || allIds.single() != packet.entry.eid || !validUuid(allIds.single())) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        }
        return WifiSendResult.Journal(packet.entry.eid)
    }

    fun commandResult(body: ByteArray, packet: RelayPacket): WifiSendResult.Command {
        val expected = packet.entry.commandId
        if (packet.kind != RelayPacketKind.COMMAND || expected == null) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        }
        val response = NetworkHttp.decode(body, WifiCommandResponse.serializer())
        if (response.commandId != expected || response.commandId != packet.idempotencyKey) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        }
        return WifiSendResult.Command(expected, response.duplicate)
    }

    private fun validUuid(value: String): Boolean = try {
        UUID.fromString(value).toString() == value
    } catch (_: IllegalArgumentException) {
        false
    }

    private fun sealedSize(data: String): Int = try {
        StrictBase64.decode(data, RelayOutbox.MAX_JOURNAL_ENTRY_BYTES).size
    } catch (_: CoreException) {
        Int.MAX_VALUE
    }
}

@Serializable
private data class WifiJournalResponse(
    val accepted: List<String>,
    val duplicates: List<String>,
)

@Serializable
private data class WifiCommandResponse(
    @SerialName("command_id") val commandId: String,
    val duplicate: Boolean,
)

internal fun ByteArray.toHex(): String = joinToString("") { "%02x".format(it.toInt() and 0xff) }
