package ru.danchenko.courtmonitor.core

import java.net.URI
import java.time.Instant
import java.util.Base64
import java.util.UUID
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Состояние установки и подключения. Не data class: случайный toString не должен раскрывать секреты.
 * Одноразовый Wi-Fi code сюда не передаётся и не сериализуется.
 */
class PairingState internal constructor(
    val installId: String,
    val nodeId: String,
    private val encodedFirmKey: String? = null,
    val relay: URI? = null,
    val activationKey: String? = null,
    val wifi: WifiEndpoint? = null,
    val wifiPairToken: String? = null,
    val telegramBotUserId: Long? = null,
    val gist: String? = null,
    val gistToken: String? = null,
    internal val licenseBlob: String? = null,
    internal val roleBlob: String? = null,
) {
    val isPaired: Boolean get() = encodedFirmKey != null

    init {
        try {
            if (UUID.fromString(installId).toString() != installId.lowercase()) throw IllegalArgumentException()
        } catch (_: IllegalArgumentException) {
            throw CoreException.badData("идентификатор установки")
        }
        if (!PairInfo.validNode(nodeId)) throw CoreException.badData("идентификатор узла")
        encodedFirmKey?.let { SyncKey.fromBase64Url(it) }
        if ((relay == null) != (activationKey == null)) throw CoreException.badData("relay pairing")
        relay?.let { PairInfo.validHttpsUrl(it.toString()) }
        if ((wifi == null) != (wifiPairToken == null)) throw CoreException.badData("Wi-Fi pairing")
        wifi?.let { endpoint ->
            PairInfo.validHttpsUrl(endpoint.url.toString())
            if (PairInfo.validSpkiPin(endpoint.pinnedSpki) != endpoint.pinnedSpki || !PairInfo.validNode(endpoint.pcNode)) {
                throw CoreException.badData("Wi-Fi endpoint")
            }
        }
        if (wifiPairToken != null && !PairInfo.validPairToken(wifiPairToken)) {
            throw CoreException.badData("Wi-Fi pair token")
        }
        if (telegramBotUserId != null && PairInfo.validTelegramUserId(telegramBotUserId.toString()) != telegramBotUserId) {
            throw CoreException.badData("Telegram bot user id")
        }
        if (encodedFirmKey == null && listOf(
                relay, activationKey, wifi, wifiPairToken, telegramBotUserId, gist, gistToken, licenseBlob, roleBlob,
            ).any { it != null }
        ) throw CoreException.badData("подключение без ключа")
    }

    fun firmKey(): SyncKey? = encodedFirmKey?.let { SyncKey.fromBase64Url(it) }

    fun access(now: Instant = Instant.now()): VerifiedAccess =
        SignedDocuments.verifyAccess(licenseBlob, roleBlob, installId, now)

    internal fun withPairing(pair: PairInfo, wifiPairToken: String?): PairingState {
        if (pair.wifi != null && (wifiPairToken == null || !PairInfo.validPairToken(wifiPairToken))) {
            throw CoreException.badData("Wi-Fi pairing требует постоянный pair token")
        }
        return PairingState(
            installId = installId,
            nodeId = nodeId,
            encodedFirmKey = encodeKey(pair.key),
            relay = pair.relay,
            activationKey = pair.activationKey,
            wifi = pair.wifi?.endpoint,
            wifiPairToken = if (pair.wifi == null) null else wifiPairToken,
            telegramBotUserId = pair.telegramBotUserId,
            gist = pair.gist,
            gistToken = pair.token,
        )
    }

    internal fun samePairing(other: PairingState): Boolean =
        data().copy(licenseBlob = null, roleBlob = null) == other.data().copy(licenseBlob = null, roleBlob = null)

    internal fun withAccess(access: VerifiedAccess): PairingState = PairingState(
        installId = installId,
        nodeId = nodeId,
        encodedFirmKey = encodedFirmKey,
        relay = relay,
        activationKey = activationKey,
        wifi = wifi,
        wifiPairToken = wifiPairToken,
        telegramBotUserId = telegramBotUserId,
        gist = gist,
        gistToken = gistToken,
        licenseBlob = access.licenseBlob,
        roleBlob = access.roleBlob,
    )

    /** Сброс сохраняет install_id, но выдаёт новый node_id: старые канальные состояния нельзя переиспользовать. */
    fun reset(): PairingState = PairingState(installId, freshNodeId())

    override fun toString(): String = "PairingState(paired=$isPaired)"

    internal fun data(): PairingStateData = PairingStateData(
        installId = installId,
        nodeId = nodeId,
        firmKey = encodedFirmKey,
        relay = relay?.toString(),
        activationKey = activationKey,
        wifi = wifi?.let { WifiStateData(it.url.toString(), it.pinnedSpki, it.pcNode) },
        wifiPairToken = wifiPairToken,
        telegramBotUserId = telegramBotUserId,
        gist = gist,
        gistToken = gistToken,
        licenseBlob = licenseBlob,
        roleBlob = roleBlob,
    )

    companion object {
        fun fresh(): PairingState = PairingState(
            installId = UUID.randomUUID().toString(),
            nodeId = freshNodeId(),
        )

        internal fun freshNodeId(): String = "android" + newGid().take(10)

        internal fun from(data: PairingStateData): PairingState {
            if (data.v != PairingStateData.VERSION) throw CoreException.badData("версия состояния")
            return PairingState(
                installId = data.installId,
                nodeId = data.nodeId,
                encodedFirmKey = data.firmKey,
                relay = data.relay?.let { PairInfo.validHttpsUrl(it) },
                activationKey = data.activationKey,
                wifi = data.wifi?.let {
                    WifiEndpoint(PairInfo.validHttpsUrl(it.url), it.pinnedSpki, it.pcNode)
                },
                wifiPairToken = data.wifiPairToken,
                telegramBotUserId = data.telegramBotUserId,
                gist = data.gist,
                gistToken = data.gistToken,
                licenseBlob = data.licenseBlob,
                roleBlob = data.roleBlob,
            )
        }

        private fun encodeKey(key: SyncKey): String =
            Base64.getUrlEncoder().withoutPadding().encodeToString(key.raw)
    }
}

@Serializable
internal data class WifiStateData(
    val url: String,
    @SerialName("spki") val pinnedSpki: String,
    @SerialName("pc_node") val pcNode: String,
)

@Serializable
internal data class PairingStateData(
    @SerialName("install_id") val installId: String,
    @SerialName("node_id") val nodeId: String,
    val v: Int = VERSION,
    @SerialName("firm_key") val firmKey: String? = null,
    val relay: String? = null,
    @SerialName("activation_key") val activationKey: String? = null,
    val wifi: WifiStateData? = null,
    @SerialName("wifi_pair_token") val wifiPairToken: String? = null,
    @SerialName("telegram_bot_user_id") val telegramBotUserId: Long? = null,
    val gist: String? = null,
    @SerialName("gist_token") val gistToken: String? = null,
    @SerialName("license") val licenseBlob: String? = null,
    @SerialName("role") val roleBlob: String? = null,
) {
    companion object {
        const val VERSION = 1
    }
}
