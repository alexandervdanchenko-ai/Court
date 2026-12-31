package ru.danchenko.courtmonitor.core

import java.net.URI
import java.util.Collections
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * Dormant client staging for the synthetic page/1 shared-link contract.
 * No transport, pairing, credentials, local registry mutation or court I/O.
 * The caller MUST authenticate the response and request binding on the
 * independently proved account channel first. This is not an authorizer.
 */
internal object SharedLinkPageReceiver {
    private const val PAGE_ITEMS = 2048
    private const val PAGE_BYTES = 512 * 1024
    private val hex64 = Regex("[0-9a-f]{64}")
    private val hex32 = Regex("[0-9a-f]{32}")
    private val unsigned = Regex("0|[1-9][0-9]{0,18}")
    private val decimal = Regex("[0-9]{1,20}")
    private val guid = "[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
    private val mos = Regex("/(?:mgs|(?:rs|ms)/[a-z0-9-]{1,80})/services/cases/[a-z0-9-]{1,80}/details/$guid")
    private val kad = Regex("/Card/" + guid.replace("A-F", ""))
    private val vs = Regex("/lk/practice/claims/[0-9]{1,20}")
    private val opaque = Regex("(?:$guid|[0-9A-Fa-f]{32})")
    private val dns = Regex("[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
    private val pageFields = setOf("snapshot", "revision", "offset", "total", "links", "complete", "next")
    private val sudrfFields = setOf("name", "name_op", "srv_num", "case_id", "case_uid", "_uid",
        "delo_id", "_deloId", "new", "_new", "_hideJudge")

    // All tokens here are opaque local identity digests, not bearer credentials.
    // Scope and installed grant expiry come from the independently authenticated
    // consent/device handshake; do not infer them from untrusted page JSON.
    data class Admission(
        val accountScope: String,
        val role: Int,
        val sessionDigest: String,
        val deviceDigest: String,
        val generation: String,
        val issued: Long,
        val expires: Long,
        val consent: Boolean,
    )

    class View internal constructor(val accountScope: String, val revision: Long, links: List<String>) {
        val links: List<String> = Collections.unmodifiableList(links.toList())
    }

    class Delta internal constructor(val view: View, added: List<String>, removed: List<String>) {
        val added: List<String> = Collections.unmodifiableList(added.toList())
        // Advisory only. A removed shared link never authorizes local deletion.
        val removed: List<String> = Collections.unmodifiableList(removed.toList())
    }

    // Only the transport verifier supplies this. It must verify AEAD, channel
    // proof, exact scope and reply-to binding to the encrypted request, not
    // simply copy the reply_to field or allow arbitrary local caller bytes.
    class VerifiedReply(
        val admission: Admission,
        val requestCursor: String?,
        val requestDigest: String,
        body: ByteArray,
    ) {
        private val data = body.takeIf { it.size in 1..PAGE_BYTES }?.copyOf() ?: deny()
        internal fun bytes() = data.copyOf()
    }

    private fun deny(): Nothing = throw IllegalArgumentException("Invalid or stale shared-link page")
    private fun number(value: String) = decimal.matches(value) && value.any { it != '0' }

    /**
     * Exact already-canonical link membership, not the independent public
     * fetch allowlist. It must never be used to launch a browser or request.
     * Mirror courtmon.shared_link_view canonical OUTPUT, not paste aliases.
     */
    internal fun canonicalWireLink(raw: String): Boolean {
        if (raw.length !in 1..4096 || raw.any { it.code !in 33..126 || it in "\\%#@" }) return false
        return try {
            val uri = URI(raw)
            val host = uri.host ?: return false
            if (uri.scheme != "https" || uri.rawAuthority != host || uri.userInfo != null ||
                uri.port != -1 || uri.fragment != null || host != host.lowercase(java.util.Locale.ROOT)) return false
            val path = uri.rawPath ?: return false
            val query = uri.rawQuery
            when {
                host == "www.mos-gorsud.ru" -> query == null && mos.matches(path)
                host == "kad.arbitr.ru" -> query == null && kad.matches(path)
                host == "www.vsrf.ru" -> query == null && vs.matches(path)
                host.endsWith(".sudrf.ru") && host.split('.').all { dns.matches(it) } ->
                    path == "/modules.php" && sudrf(query)
                else -> false
            }
        } catch (_: Exception) { false }
    }

    private fun sudrf(query: String?): Boolean {
        if (query == null) return false
        val pairs = query.split('&')
        val fields = linkedMapOf<String, String>()
        for (pair in pairs) {
            val parts = pair.split('=', limit = 2)
            if (parts.size != 2 || parts[0] !in sudrfFields || parts[1].isEmpty() ||
                fields.put(parts[0], parts[1]) != null) return false
        }
        if (fields.keys.toList() != fields.keys.sorted() || fields["name"] != "sud_delo" ||
            fields["name_op"] != "case" || !number(fields["srv_num"] ?: "")) return false
        val selectors = listOf("case_id", "case_uid", "_uid").filter { it in fields }
        if (selectors.size != 1 || ("delo_id" in fields && "_deloId" in fields) ||
            ("new" in fields && "_new" in fields)) return false
        return fields.all { (key, value) ->
            when (key) {
                "name", "name_op" -> true
                "srv_num", "case_id", "delo_id", "_deloId" -> number(value)
                "case_uid", "_uid" -> opaque.matches(value)
                "new", "_new", "_hideJudge" -> value == "0" || value == "1"
                else -> false
            }
        }
    }

    private fun JsonElement?.string(): String =
        (this as? JsonPrimitive)?.takeIf { it.isString }?.content ?: deny()
    private fun JsonElement?.integer(): Long =
        (this as? JsonPrimitive)?.takeUnless { it.isString }?.content
            ?.takeIf(unsigned::matches)?.toLongOrNull() ?: deny()
    private fun JsonElement?.boolean(): Boolean =
        when ((this as? JsonPrimitive)?.takeUnless { it.isString }?.content) {
            "true" -> true
            "false" -> false
            else -> deny()
        }

    // Expected envelope -> page -> links array, with no escaped characters
    // in the exact canonical wire. Bound structural depth before JSON parsing.
    private fun boundedShape(raw: ByteArray): Boolean {
        if (raw.size !in 1..PAGE_BYTES) return false
        var depth = 0
        var quoted = false
        for (byte in raw) {
            val value = byte.toInt()
            if (value !in 32..126 || value == 92) return false
            if (value == 34) quoted = !quoted
            else if (!quoted) when (value) {
                123, 91 -> if (++depth > 3) return false
                125, 93 -> if (--depth < 0) return false
            }
        }
        return !quoted && depth == 0
    }

    private fun validate(grant: Admission, now: Long) {
        if (!grant.consent || !hex64.matches(grant.accountScope) || grant.role !in 0..1 ||
            !hex64.matches(grant.sessionDigest) || !hex64.matches(grant.deviceDigest) ||
            !hex64.matches(grant.generation) || grant.issued < 0 ||
            grant.expires <= grant.issued || grant.expires - grant.issued > 900L ||
            now < grant.issued || now >= grant.expires) deny()
    }

    /**
     * Request page/1 with cursor null, then single-use continuation. All links
     * staged in memory. Partial/failing/auth-lost reads return no delta.
     * Reauth callback is mandatory before/after each response and final release.
     * No registry count cap; per-page server protocol bounds only.
     */
    fun readComplete(
        expected: Admission,
        current: () -> Admission?,
        now: () -> Long,
        previous: View?,
        fetchVerified: (String?) -> VerifiedReply,
    ): Delta {
        var lastTime = -1L
        fun gate() {
            val time = now()
            validate(expected, time)
            if (time < lastTime || current() != expected) deny()
            lastTime = time
        }
        gate()
        if (previous != null && (previous.accountScope != expected.accountScope ||
                previous.revision < 0 || previous.links != previous.links.distinct().sorted() ||
                previous.links.any { !canonicalWireLink(it) })) deny()
        val staged = linkedSetOf<String>()
        val usedCursors = mutableSetOf<String>()
        val requestDigests = mutableSetOf<String>()
        var cursor: String? = null
        var snapshot: String? = null
        var revision = -1L
        var total = -1L
        while (true) {
            gate()
            val response = fetchVerified(cursor)
            gate()
            if (response.admission != expected || response.requestCursor != cursor ||
                !hex64.matches(response.requestDigest) || !requestDigests.add(response.requestDigest)) deny()
            val raw = response.bytes()
            // Canonical page contract only contains bounded ASCII keys and
            // values. Reject invalid UTF-8/duplicate keys/noncanonical bytes.
            if (!boundedShape(raw)) deny()
            val envelope = try {
                PersistentJson.json.parseToJsonElement(raw.toString(Charsets.UTF_8)) as? JsonObject ?: deny()
            } catch (_: Exception) { deny() }
            if (envelope.keys != setOf("reply_to", "result") ||
                envelope["reply_to"].string() != response.requestDigest ||
                !PersistentJson.bytes(envelope).contentEquals(raw)) deny()
            val page = envelope["result"] as? JsonObject ?: deny()
            if (page.keys != pageFields) deny()
            val nextSnapshot = page["snapshot"].string()
            val nextRevision = page["revision"].integer()
            val nextTotal = page["total"].integer()
            if (!hex32.matches(nextSnapshot) || nextTotal > nextRevision ||
                page["offset"].integer() != staged.size.toLong()) deny()
            if (snapshot == null) {
                snapshot = nextSnapshot; revision = nextRevision; total = nextTotal
                if (previous != null && revision < previous.revision) deny()
            } else if (snapshot != nextSnapshot || revision != nextRevision || total != nextTotal) deny()
            val links = page["links"] as? JsonArray ?: deny()
            if (links.size > PAGE_ITEMS || (links.isEmpty() && total != 0L)) deny()
            for (link in links) {
                val url = link.string()
                if (!canonicalWireLink(url) || !staged.add(url)) deny()
            }
            val count = staged.size.toLong()
            val done = count == total
            if (count > total || page["complete"].boolean() != done) deny()
            if (done) {
                if (page["next"] != JsonNull) deny()
                val after = staged.sorted()
                if (previous != null && revision == previous.revision && after != previous.links) deny()
                val before = previous?.links.orEmpty().toHashSet()
                val delta = Delta(View(expected.accountScope, revision, after),
                    after.filter { it !in before }, before.filter { it !in staged }.sorted())
                gate()
                return delta
            }
            val successor = page["next"].string()
            if (!hex64.matches(successor) || !usedCursors.add(successor)) deny()
            cursor = successor
        }
    }
}
