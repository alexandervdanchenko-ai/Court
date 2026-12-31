package ru.danchenko.courtmonitor.core

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

class WifiPairingResult(val endpoint: WifiEndpoint, val pairToken: String) {
    override fun toString(): String = "WifiPairingResult(pcNode=${endpoint.pcNode})"
}

/** Локальный HTTPS с pinned SPKI. ACK не является подтверждением применения будущего v2-снимка. */
class WifiChannel(
    state: PairingState,
    private val transport: HttpTransport = HttpsTransport.wifi(
        state.wifi?.pinnedSpki ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED),
    ),
) {
    private val endpoint = state.wifi ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
    private val pairToken = state.wifiPairToken ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
    private val firmKey = state.firmKey() ?: throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
    private val nodeId = state.nodeId
    val pcNode: String get() = endpoint.pcNode

    init {
        if (!PairInfo.validPairToken(pairToken)) throw ChannelException(ChannelErrorKind.UNAUTHORIZED)
    }

    fun send(packet: RelayPacket): WifiSendResult {
        if (packet.entry.n != nodeId) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        val isJournal = packet.kind == RelayPacketKind.JOURNAL
        val body = if (isJournal) WifiPacketPolicy.journalBody(packet) else WifiPacketPolicy.commandBody(packet)
        val request = NetworkHttp.request(
            endpoint.url,
            if (isJournal) "/journal" else "/commands",
            "POST",
            body = body,
            authorization = pairToken,
            idempotencyKey = packet.idempotencyKey,
        )
        val response = NetworkHttp.perform(transport, request)
        NetworkHttp.requireSuccess(response)
        if (response.status != 200 && !(response.status == 201 && !isJournal)) {
            throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
        }
        return if (isJournal) WifiPacketPolicy.journalResult(response.body, packet)
        else WifiPacketPolicy.commandResult(response.body, packet)
    }

    /** Wi-Fi не продвигает relay base_seq: подтверждается только конкретный transport packet. */
    fun sendNext(outbox: RelayOutbox): WifiSendResult? {
        if (outbox.nodeId != nodeId) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        val packet = outbox.packet() ?: return null
        val result = send(packet)
        outbox.acknowledgeWifi(packet.id)
        return result
    }

    /** Возвращает проверенный снимок, но не продвигает wifi_after до фактического применения. */
    fun readSnapshot(after: Long): VerifiedSnapshot? {
        if (after < 0) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
        val request = NetworkHttp.request(
            endpoint.url, "/snapshot", "GET", query = "after=$after",
            authorization = pairToken, accept = "application/octet-stream",
        )
        val response = NetworkHttp.perform(transport, request, MobileCrypto.MAX_SNAPSHOT_BYTES)
        NetworkHttp.requireSuccess(response)
        if (response.status == 204) {
            if (response.body.isNotEmpty()) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, 204)
            return null
        }
        if (response.status != 200 ||
            !response.header("Content-Type").equals("application/octet-stream", ignoreCase = true)
        ) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)

        val headers = WifiSnapshotHeaders.from(response)
        headers.validateCiphertext(response.body)
        val snapshot = try {
            MobileCrypto.decodeSnapshot(response.body, firmKey)
        } catch (_: CoreException) {
            throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT, response.status)
        }
        val stamp = headers.stamp(snapshot, endpoint.pcNode)
        if (stamp.sequence <= after) throw ChannelException(ChannelErrorKind.INVALID_SNAPSHOT, response.status)
        return VerifiedSnapshot(snapshot, stamp)
    }

    companion object {
        fun pair(
            pairing: WifiPairing,
            nodeId: String,
            name: String,
            transport: HttpTransport = HttpsTransport.wifi(pairing.endpoint.pinnedSpki),
        ): WifiPairingResult {
            val visibleName = name.trim()
            if (!PairInfo.validNode(nodeId) || !PairInfo.validOneTimeCode(pairing.code) ||
                visibleName.isEmpty() || visibleName.length > 80 || visibleName.any { it.code < 32 || it.code == 127 }
            ) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE)
            val body = NetworkHttp.jsonBody(buildJsonObject {
                put("code", pairing.code)
                put("node_id", nodeId)
                put("name", visibleName)
            })
            val request = NetworkHttp.request(pairing.endpoint.url, "/pair", "POST", body = body)
            val response = NetworkHttp.perform(transport, request)
            NetworkHttp.requireSuccess(response)
            if (response.status != 200) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
            val result = NetworkHttp.decode(response.body, WifiPairResponse.serializer())
            if (result.protocol != 2 || result.pcNode != pairing.endpoint.pcNode ||
                !PairInfo.validPairToken(result.pairToken)
            ) throw ChannelException(ChannelErrorKind.INVALID_RESPONSE, response.status)
            return WifiPairingResult(pairing.endpoint, result.pairToken)
        }
    }
}

@Serializable
private data class WifiPairResponse(
    @SerialName("pair_token") val pairToken: String,
    @SerialName("pc_node") val pcNode: String,
    val protocol: Int,
)
