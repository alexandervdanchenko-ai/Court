package ru.danchenko.courtmonitor.core

import java.net.URI
import java.security.MessageDigest
import java.time.Instant
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

sealed interface RelaySendResult {
    data class Journal(val entryId: String, val sequence: Long, val nextCursor: Long) : RelaySendResult
    data class Command(val commandId: String, val sequence: Long, val duplicate: Boolean) : RelaySendResult
}

/** Доверенные author/sequence получены изнутри AES-GCM v2, а не из transport-полей relay. */
class VerifiedSnapshot(val snapshot: MobileSnapshot, val stamp: SnapshotStamp) {
    override fun toString(): String = "VerifiedSnapshot(node=${stamp.nodeId}, sequence=${stamp.sequence})"
}

class RelaySnapshot(
    val snapshot: MobileSnapshot,
    val stamp: SnapshotStamp,
    val serverSequence: Long,
) {
    override fun toString(): String = "RelaySnapshot(node=${stamp.nodeId}, serverSequence=$serverSequence)"
}

/** Передаёт сохранённые sealed-пакеты и отдельно принимает подписанные license/role ответы. */
class RelayClient(
    state: PairingState,
    private val transport: HttpTransport = HttpsTransport.relay(),
) {
    private val base: URI = state.relay ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
    private val activationKey: String = state.activationKey ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
    private val installId = state.installId
    private val nodeId = state.nodeId
    private val firmKey = state.firmKey()

    /** Activation не считается сохранённой, пока EncryptedPairingStore атомарно не примет VerifiedAccess. */
    fun activate(now: Instant = Instant.now()): VerifiedAccess = licenseExchange("/api/activate", now)

    fun refreshLicense(now: Instant = Instant.now()): VerifiedAccess = licenseExchange("/api/license", now)

    private fun licenseExchange(path: String, now: Instant): VerifiedAccess {
        val body = NetworkHttp.jsonBody(buildJsonObject {
            put("key", activationKey)
            put("install_id", installId)
            put("machine_info", buildJsonObject {
                put("platform", "Android")
                put("node_id", nodeId)
            })
        })
        val request = NetworkHttp.request(base, path, "POST", body = body)
        val response = NetworkHttp.perform(transport, request)
        NetworkHttp.requireSuccess(response)
        if (response.status != 200) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
        val decoded = NetworkHttp.decode(response.body, RelayLicenseResponse.serializer())
        return SignedDocuments.verifyAccess(decoded.license, decoded.role, installId, now)
    }

    fun send(packet: RelayPacket): RelaySendResult {
        if (packet.entry.n != nodeId) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        val isJournal = packet.kind == RelayPacketKind.JOURNAL
        val request = NetworkHttp.request(
            base = base,
            path = if (isJournal) "/api/sync/journal" else "/api/sync/commands",
            method = "POST",
            body = packet.body,
            authorization = activationKey,
            installId = installId,
            idempotencyKey = packet.idempotencyKey,
        )
        val response = NetworkHttp.perform(transport, request)
        NetworkHttp.requireSuccess(response, journalMismatch = isJournal)
        if (isJournal) {
            if (response.status != 200) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
            val ack = NetworkHttp.decode(response.body, RelayJournalResponse.serializer())
            val accepted = ack.accepted.singleOrNull()
            if (accepted == null || accepted.entryId != packet.entry.eid || accepted.sequence <= 0 ||
                ack.nextCursor < maxOf(packet.baseSeq, accepted.sequence)
            ) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
            return RelaySendResult.Journal(accepted.entryId, accepted.sequence, ack.nextCursor)
        }
        if (response.status !in setOf(200, 201)) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
        }
        val ack = NetworkHttp.decode(response.body, RelayCommandResponse.serializer())
        if (ack.commandId != packet.entry.commandId || ack.commandId != packet.idempotencyKey || ack.sequence <= 0) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
        }
        return RelaySendResult.Command(ack.commandId, ack.sequence, ack.duplicate)
    }

    /** ACK удаляет transport packet только после проверки eid/command_id; base mismatch сюда не доходит. */
    fun sendNext(outbox: RelayOutbox): RelaySendResult? {
        if (outbox.nodeId != nodeId) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        val packet = outbox.packet() ?: return null
        return when (val result = send(packet)) {
            is RelaySendResult.Journal -> {
                outbox.acknowledge(packet.id, result.nextCursor)
                result
            }
            is RelaySendResult.Command -> {
                outbox.acknowledge(packet.id, packet.baseSeq)
                result
            }
        }
    }

    /** Снимки только читаются и проверяются; cursor/high-water продвигает вызывающий код после применения. */
    fun readSnapshots(author: String? = null, after: Long = 0): List<RelaySnapshot> {
        if (after < 0 || (author == null && after != 0L) ||
            (author != null && !PairInfo.validNode(author))
        ) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        val key = firmKey ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
        val query = buildList {
            author?.let { add("node_id=$it") }
            if (author != null) add("after=$after")
        }.joinToString("&").takeIf { it.isNotEmpty() }
        val request = NetworkHttp.request(
            base, "/api/sync/snapshot", "GET", query = query,
            authorization = activationKey, installId = installId,
        )
        val response = NetworkHttp.perform(transport, request, MAX_RESPONSE_BYTES)
        NetworkHttp.requireSuccess(response)
        if (response.status != 200) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
        val decoded = NetworkHttp.decode(response.body, RelaySnapshotsResponse.serializer(), MAX_RESPONSE_BYTES)
        if (decoded.items.size > MAX_ITEMS) throw ChannelException(ChannelErrorKind.TOO_LARGE, response.status)

        var aggregate = 0L
        val seen = mutableSetOf<String>()
        return decoded.items.map { item ->
            if (!PairInfo.validNode(item.nodeId) || item.serverSequence <= 0 ||
                (author != null && (item.nodeId != author || item.serverSequence <= after)) ||
                !seen.add("${item.nodeId}:${item.serverSequence}") || !validSha(item.sha256)
            ) throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT, response.status)
            val blob = try {
                StrictBase64.decode(item.blob, MAX_BLOB_BYTES)
            } catch (_: CoreException) {
                throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT, response.status)
            }
            aggregate += blob.size
            if (aggregate > MAX_AGGREGATE_BYTES) throw ChannelException(ChannelErrorKind.TOO_LARGE, response.status)
            val actual = MessageDigest.getInstance("SHA-256").digest(blob)
            if (!MessageDigest.isEqual(actual, hexSha(item.sha256))) {
                throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT, response.status)
            }
            val snapshot = try {
                MobileCrypto.decodeSnapshot(blob, key)
            } catch (_: CoreException) {
                throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT, response.status)
            }
            val stamp = try {
                SnapshotPolicy.stamp(snapshot, item.nodeId)
            } catch (_: CoreException) {
                throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT, response.status)
            }
            RelaySnapshot(snapshot, stamp, item.serverSequence)
        }
    }

    private fun validSha(value: String): Boolean = value.matches(Regex("[0-9A-Fa-f]{64}"))

    private fun hexSha(value: String): ByteArray = ByteArray(32) {
        value.substring(it * 2, it * 2 + 2).toInt(16).toByte()
    }

    companion object {
        const val MAX_RESPONSE_BYTES = 64 * 1024 * 1024
        const val MAX_BLOB_BYTES = 24 * 1024 * 1024
        const val MAX_AGGREGATE_BYTES = 32 * 1024 * 1024
        const val MAX_ITEMS = 32
    }
}

@Serializable
private data class RelayLicenseResponse(
    val license: String,
    val role: String? = null,
)

@Serializable
private data class RelayAccepted(
    @SerialName("entry_id") val entryId: String,
    @SerialName("seq") val sequence: Long,
)

@Serializable
private data class RelayJournalResponse(
    val accepted: List<RelayAccepted>,
    @SerialName("next_cursor") val nextCursor: Long,
)

@Serializable
private data class RelayCommandResponse(
    @SerialName("command_id") val commandId: String,
    @SerialName("seq") val sequence: Long,
    val duplicate: Boolean,
)

@Serializable
private data class RelaySnapshotItem(
    @SerialName("node_id") val nodeId: String,
    @SerialName("server_seq") val serverSequence: Long,
    @SerialName("blob_b64") val blob: String,
    val sha256: String,
)

@Serializable
private data class RelaySnapshotsResponse(val items: List<RelaySnapshotItem>)
