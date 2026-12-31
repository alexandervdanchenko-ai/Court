package ru.danchenko.courtmonitor.core

import java.net.URI
import java.net.URLDecoder
import java.util.Base64

/** Адрес ПК и SPKI pin могут храниться; одноразовый code и pair token — нет. */
data class WifiEndpoint(val url: URI, val pinnedSpki: String, val pcNode: String)

class WifiPairing internal constructor(val endpoint: WifiEndpoint, val code: String)

/** Разбор QR без Android Uri: один и тот же код проверяется локальными JVM-тестами. Не является data class с секретами. */
class PairInfo private constructor(
    val key: SyncKey,
    val gist: String?,
    val token: String?,
    val version: Int,
    val relay: URI?,
    val activationKey: String?,
    val wifi: WifiPairing?,
    val telegramBotUserId: Long?,
) {
    /** Явно выбирает только relay из совмещённого QR; Wi-Fi code и endpoint не переносятся в activation state. */
    fun forRelayActivation(): PairInfo {
        if (version != 2 || relay == null || activationKey == null) throw CoreException.badKey()
        return PairInfo(key, gist, token, version, relay, activationKey, null, telegramBotUserId)
    }

    companion object {
        fun parse(code: String): PairInfo {
            val text = code.trim()
            if (!text.contains("://")) return PairInfo(SyncKey.fromBase64Url(text), null, null, 1, null, null, null, null)
            val uri = try {
                URI(text)
            } catch (_: Exception) {
                throw CoreException.badKey()
            }
            if (uri.scheme != "courtmon" || uri.host != "pair" || uri.userInfo != null || uri.port != -1 ||
                !uri.path.isNullOrEmpty() || uri.fragment != null || uri.rawQuery == null
            ) throw CoreException.badKey()

            val values = linkedMapOf<String, String>()
            for (part in uri.rawQuery.split('&')) {
                val pieces = part.split('=', limit = 2)
                if (pieces.size != 2 || pieces[0].isEmpty()) throw CoreException.badKey()
                val name = percentDecode(pieces[0])
                if (values.put(name, percentDecode(pieces[1])) != null) throw CoreException.badKey()
            }
            val key = SyncKey.fromBase64Url(values["k"] ?: throw CoreException.badKey())
            val gist = values["g"]?.takeIf(String::isNotEmpty)
            val token = values["t"]?.takeIf(String::isNotEmpty)
            val version = values["v"]?.toIntOrNull() ?: if (values["v"] == null) 1 else -1
            if (version == 1) {
                if (listOf("r", "a", "h", "o", "fp", "n", "tg").any(values::containsKey)) throw CoreException.badKey()
                return PairInfo(key, gist, token, 1, null, null, null, null)
            }
            if (version != 2) throw CoreException.badKey()

            val wifiNames = listOf("h", "o", "fp", "n")
            val presentWifi = wifiNames.filter(values::containsKey)
            val wifi = if (presentWifi.isEmpty()) {
                null
            } else {
                if (presentWifi.size != wifiNames.size) throw CoreException.badKey()
                val url = validHttpsUrl(values["h"]!!)
                val pin = validSpkiPin(values["fp"]!!) ?: throw CoreException.badKey()
                val node = values["n"]!!.also { if (!validNode(it)) throw CoreException.badKey() }
                val oneTimeCode = values["o"]!!.also { if (!validOneTimeCode(it)) throw CoreException.badKey() }
                WifiPairing(WifiEndpoint(url, pin, node), oneTimeCode)
            }

            val hasRelay = values.containsKey("r") || values.containsKey("a")
            val relay = if (hasRelay) validHttpsUrl(values["r"] ?: throw CoreException.badKey()) else null
            val activation = if (hasRelay) values["a"]?.takeIf(String::isNotEmpty) ?: throw CoreException.badKey() else null
            val telegram = values["tg"]?.let { validTelegramUserId(it) ?: throw CoreException.badKey() }
            if (wifi == null && relay == null && telegram == null) throw CoreException.badKey()
            return PairInfo(key, gist, token, 2, relay, activation, wifi, telegram)
        }

        private fun percentDecode(value: String): String = try {
            URLDecoder.decode(value, "UTF-8")
        } catch (_: Exception) {
            throw CoreException.badKey()
        }

        internal fun validHttpsUrl(value: String): URI {
            val uri = try {
                URI(value)
            } catch (_: Exception) {
                throw CoreException.badKey()
            }
            if (uri.scheme != "https" || uri.host.isNullOrEmpty() || uri.userInfo != null ||
                uri.query != null || uri.fragment != null || uri.isOpaque
            ) throw CoreException.badKey()
            return uri
        }

        fun validTelegramUserId(text: String): Long? {
            if (!text.matches(Regex("[1-9][0-9]{0,18}"))) return null
            return text.toLongOrNull()?.takeIf { it > 0 }
        }

        fun validNode(node: String): Boolean = node.matches(Regex("[A-Za-z0-9_-]{3,40}"))

        fun validSpkiPin(text: String): String? =
            text.takeIf { it.matches(Regex("[0-9A-Fa-f]{64}")) }?.lowercase()

        fun validPairToken(text: String): Boolean =
            text.length in 32..512 && text.all { it.code in 33..126 }

        fun validOneTimeCode(text: String): Boolean {
            if (text.length >= 32 && text.length % 2 == 0 && text.matches(Regex("[0-9A-Fa-f]+"))) return true
            if (text.isEmpty() || text.length % 4 == 1 || !text.matches(Regex("[A-Za-z0-9_-]+"))) return false
            return try {
                val decoded = Base64.getUrlDecoder().decode(text)
                decoded.size >= 16 && Base64.getUrlEncoder().withoutPadding().encodeToString(decoded) == text
            } catch (_: IllegalArgumentException) {
                false
            }
        }
    }
}
