package ru.danchenko.courtmonitor.core

import java.security.MessageDigest
import java.time.Instant
import java.util.ArrayDeque
import java.util.Base64
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonArray
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class NetworkClientsTest {
    @Test
    fun `relay journal reuses exact body and key then acknowledges matching eid`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueEdit("cases", "case-1", buildJsonObject { put("status", "new") }, key = firmKey())
        val packet = outbox.packet()!!
        val transport = FakeTransport().also {
            it.reply(200, """{"accepted":[{"entry_id":"${packet.entry.eid}","seq":1}],"next_cursor":1}""")
        }

        val result = RelayClient(state, transport).sendNext(outbox) as RelaySendResult.Journal
        assertEquals(packet.entry.eid, result.entryId)
        assertEquals(1, result.nextCursor)
        assertEquals(0, outbox.count())
        assertEquals(1, outbox.baseSeq())
        assertNull(outbox.activePacket())

        val call = transport.calls.single()
        assertEquals("https://relay.example/api/sync/journal", call.request.url.toString())
        assertEquals("POST", call.request.method)
        assertEquals("Bearer $ACTIVATION", call.request.headers["Authorization"])
        assertEquals(state.installId, call.request.headers["X-CourtMon-Install-Id"])
        assertEquals(packet.id, call.request.headers["Idempotency-Key"])
        assertArrayEquals(packet.body, call.request.body)
    }

    @Test
    fun `relay command preserves q zero body and does not advance journal base`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueCommand("command-1", "check_all", "{}", firmKey())
        val packet = outbox.packet()!!
        val transport = FakeTransport().also {
            it.reply(201, """{"command_id":"command-1","seq":9,"duplicate":false}""")
        }

        val result = RelayClient(state, transport).sendNext(outbox) as RelaySendResult.Command
        assertEquals("command-1", result.commandId)
        assertEquals(9, result.sequence)
        assertFalse(result.duplicate)
        assertEquals(1, outbox.nextQ())
        assertEquals(0, outbox.baseSeq())
        assertArrayEquals(packet.body, transport.calls.single().request.body)
        val body = Json.parseToJsonElement(String(packet.body, Charsets.UTF_8)).jsonObject
        assertEquals(0, firmKey().readJournalLine(packet.entry.data)["q"]!!.jsonPrimitive.content.toInt())
        assertEquals(state.nodeId, body["node_id"]!!.jsonPrimitive.content)
        assertFalse("base_seq" in body)
    }

    @Test
    fun `base mismatch and invalid relay ack leave frozen packet untouched`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueEdit("cases", "case-1", buildJsonObject { put("notes", "сведения дела") }, key = firmKey())
        val packet = outbox.packet()!!
        val transport = FakeTransport().also {
            it.reply(409, """{"code":"journal_base_mismatch"}""")
            it.reply(200, """{"accepted":[{"entry_id":"00000000-0000-4000-8000-000000000000","seq":1}],"next_cursor":1}""")
            it.reply(200, """{"accepted":[{"entry_id":"${packet.entry.eid}","seq":0}],"next_cursor":0}""")
        }
        val client = RelayClient(state, transport)

        val mismatch = assertThrows(ChannelException::class.java) { client.sendNext(outbox) }
        assertEquals(ChannelErrorKind.JOURNAL_BASE_MISMATCH, mismatch.kind)
        assertEquals(packet, outbox.activePacket())
        repeat(2) {
            val invalid = assertThrows(ChannelException::class.java) { client.sendNext(outbox) }
            assertEquals(ChannelErrorKind.INVALID_RESPONSE, invalid.kind)
            assertEquals(packet, outbox.activePacket())
            assertEquals(0, outbox.baseSeq())
        }
    }

    @Test
    fun `http policy separates redirect auth access and license without secrets`() {
        val state = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueEdit("cases", "case-1", buildJsonObject { put("status", "new") }, key = firmKey())
        val packet = outbox.packet()!!
        val transport = FakeTransport().also {
            it.reply(302, "", mapOf("Location" to listOf("https://attacker.invalid/collect")))
            it.reply(401, """{"code":"bad_key","detail":"$ACTIVATION"}""")
            it.reply(403, """{"code":"access_denied"}""")
            it.reply(403, """{"code":"license_locked"}""")
        }
        val client = RelayClient(state, transport)
        val expected = listOf(
            ChannelErrorKind.REDIRECT_REJECTED,
            ChannelErrorKind.UNAUTHORIZED,
            ChannelErrorKind.ACCESS_DENIED,
            ChannelErrorKind.LICENSE_LOCKED,
        )
        for (kind in expected) {
            val error = assertThrows(ChannelException::class.java) { client.sendNext(outbox) }
            assertEquals(kind, error.kind)
            assertFalse(error.message.orEmpty().contains(ACTIVATION))
            assertFalse(error.message.orEmpty().contains("Bearer"))
            assertEquals(packet, outbox.activePacket())
        }
        assertEquals(4, transport.calls.size)
    }

    @Test
    fun `wifi body omits relay routing and duplicate ack preserves relay base`() {
        val state = wifiState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueEdit("cases", "old", buildJsonObject { put("status", "old") }, key = firmKey())
        outbox.acknowledge(outbox.packet()!!.id, 5)
        outbox.enqueueEdit("cases", "new", buildJsonObject { put("status", "new") }, key = firmKey())
        val packet = outbox.packet()!!
        assertEquals(5, packet.baseSeq)
        val transport = FakeTransport().also {
            it.reply(200, """{"accepted":[],"duplicates":["${packet.entry.eid}"]}""")
        }

        val result = WifiChannel(state, transport).sendNext(outbox) as WifiSendResult.Journal
        assertEquals(packet.entry.eid, result.entryId)
        assertEquals(5, outbox.baseSeq())
        assertEquals(0, outbox.count())
        val request = transport.calls.single().request
        assertEquals("https://local.test:9443/journal", request.url.toString())
        assertEquals(packet.id, request.headers["Idempotency-Key"])
        assertEquals("Bearer $WIFI_TOKEN", request.headers["Authorization"])
        val body = Json.parseToJsonElement(String(request.body!!, Charsets.UTF_8)).jsonObject
        assertEquals(setOf("entries"), body.keys)
        val entry = body["entries"]!!.jsonArray.single().jsonObject
        assertEquals(setOf("entry_id", "data"), entry.keys)
        assertFalse(String(request.body!!, Charsets.UTF_8).contains("base_seq"))
        assertFalse(String(request.body!!, Charsets.UTF_8).contains("node_id"))
    }

    @Test
    fun `wifi rejects unknown repeated or ambiguous journal ack`() {
        val state = wifiState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueEdit("cases", "case-1", buildJsonObject { put("status", "new") }, key = firmKey())
        val packet = outbox.packet()!!
        val other = "00000000-0000-4000-8000-000000000000"
        val bodies = listOf(
            """{"accepted":[],"duplicates":[]}""",
            """{"accepted":["${packet.entry.eid}"],"duplicates":["${packet.entry.eid}"]}""",
            """{"accepted":["$other"],"duplicates":[]}""",
            """{"accepted":["${packet.entry.eid}"],"duplicates":["$other"]}""",
            """{"accepted":["${packet.entry.eid}","${packet.entry.eid}"],"duplicates":[]}""",
        )
        val transport = FakeTransport().also { fake -> bodies.forEach { fake.reply(200, it) } }
        val channel = WifiChannel(state, transport)
        for (ignored in bodies) {
            val error = assertThrows(ChannelException::class.java) { channel.sendNext(outbox) }
            assertEquals(ChannelErrorKind.INVALID_RESPONSE, error.kind)
            assertEquals(packet, outbox.activePacket())
        }
    }

    @Test
    fun `wifi command body and result retain original command id`() {
        val state = wifiState()
        val outbox = RelayOutbox(MemoryStorage(), state.nodeId)
        outbox.enqueueCommand("wifi-command-1", "check_all", "{}", firmKey())
        val packet = outbox.packet()!!
        val transport = FakeTransport().also {
            it.reply(200, """{"command_id":"wifi-command-1","duplicate":true}""")
            it.reply(200, """{"command_id":"other-command","duplicate":false}""")
        }
        val channel = WifiChannel(state, transport)
        val result = channel.sendNext(outbox) as WifiSendResult.Command
        assertEquals("wifi-command-1", result.commandId)
        assertTrue(result.duplicate)
        assertEquals(0, outbox.baseSeq())

        outbox.enqueueCommand("wifi-command-2", "check_all", "{}", firmKey())
        val second = outbox.packet()!!
        val error = assertThrows(ChannelException::class.java) { channel.sendNext(outbox) }
        assertEquals(ChannelErrorKind.INVALID_RESPONSE, error.kind)
        assertEquals(second, outbox.activePacket())
        val firstBody = Json.parseToJsonElement(String(transport.calls[0].request.body!!, Charsets.UTF_8)).jsonObject
        assertEquals(setOf("command_id", "entry"), firstBody.keys)
    }

    @Test
    fun `relay snapshot checks digest aes gcm author sequence and strict base64`() {
        val state = relayState()
        val blob = snapshotBlob()
        val validTransport = FakeTransport().also { it.reply(200, snapshotResponse(blob)) }
        val valid = RelayClient(state, validTransport).readSnapshots("pc-fixture", after = 6).single()
        assertEquals("pc-fixture", valid.stamp.nodeId)
        assertEquals(7, valid.stamp.sequence)
        assertEquals(7, valid.serverSequence)
        assertEquals("https://relay.example/api/sync/snapshot?node_id=pc-fixture&after=6", validTransport.calls[0].request.url.toString())
        assertEquals(RelayClient.MAX_RESPONSE_BYTES, validTransport.calls[0].limit)

        val invalidBodies = mutableListOf<String>()
        invalidBodies += snapshotResponse(blob, sha = "00".repeat(32))
        invalidBodies += snapshotResponse(blob, node = "pc-other")
        invalidBodies += snapshotResponse(blob, encoded = Base64.getEncoder().encodeToString(blob) + "\n")
        val tampered = blob.copyOf().also { it[it.lastIndex] = (it.last().toInt() xor 1).toByte() }
        invalidBodies += snapshotResponse(tampered)
        for (body in invalidBodies) {
            val transport = FakeTransport().also { it.reply(200, body) }
            val error = assertThrows(ChannelException::class.java) {
                RelayClient(state, transport).readSnapshots("pc-fixture", after = 0)
            }
            assertEquals(ChannelErrorKind.INVALID_SNAPSHOT, error.kind)
        }
        val staleTransport = FakeTransport().also { it.reply(200, snapshotResponse(blob)) }
        assertThrows(ChannelException::class.java) {
            RelayClient(state, staleTransport).readSnapshots("pc-fixture", after = 7)
        }
    }

    @Test
    fun `relay snapshot rejects too many items and oversized json`() {
        val state = relayState()
        val many = buildJsonObject {
            put("items", buildJsonArray {
                repeat(RelayClient.MAX_ITEMS + 1) {
                    addJsonObject {
                        put("node_id", "pc-fixture")
                        put("server_seq", it + 1)
                        put("blob_b64", "AAAA")
                        put("sha256", "00".repeat(32))
                    }
                }
            })
        }.toString()
        val transport = FakeTransport().also { it.reply(200, many) }
        val error = assertThrows(ChannelException::class.java) { RelayClient(state, transport).readSnapshots() }
        assertEquals(ChannelErrorKind.TOO_LARGE, error.kind)

        val state2 = relayState()
        val outbox = RelayOutbox(MemoryStorage(), state2.nodeId)
        outbox.enqueueCommand("large-response", "check", "{}", firmKey())
        val largeTransport = FakeTransport().also {
            it.reply(200, ByteArray(NetworkHttp.SMALL_RESPONSE_BYTES + 1))
        }
        val large = assertThrows(ChannelException::class.java) { RelayClient(state2, largeTransport).sendNext(outbox) }
        assertEquals(ChannelErrorKind.TOO_LARGE, large.kind)
        assertEquals("large-response", outbox.packet()!!.entry.commandId)
    }

    @Test
    fun `wifi snapshot requires empty 204 octet stream and matching internal v2 stamp`() {
        val state = wifiState()
        val emptyTransport = FakeTransport().also { it.reply(204, ByteArray(0)) }
        assertNull(WifiChannel(state, emptyTransport).readSnapshot(7))

        val blob = snapshotBlob()
        val validTransport = FakeTransport().also { it.reply(200, blob, snapshotHeaders(blob, "pc-fixture", 7)) }
        val valid = WifiChannel(state, validTransport).readSnapshot(6)!!
        assertEquals(7, valid.stamp.sequence)
        assertEquals("pc-fixture", valid.stamp.nodeId)
        assertEquals("https://local.test:9443/snapshot?after=6", validTransport.calls.single().request.url.toString())
        assertEquals("application/octet-stream", validTransport.calls.single().request.headers["Accept"])

        val invalid = mutableListOf<HttpResponse>()
        invalid += HttpResponse(204, body = byteArrayOf(1))
        invalid += HttpResponse(200, mapOf("Content-Type" to listOf("application/json")), blob)
        invalid += HttpResponse(200, snapshotHeaders(blob, "pc-fixture", 7).toMutableMap().also {
            it["X-CourtMon-SHA256"] = listOf("00".repeat(32))
        }, blob)
        invalid += HttpResponse(200, snapshotHeaders(blob, "pc-other", 7), blob)
        invalid += HttpResponse(200, snapshotHeaders(blob, "pc-fixture", 8), blob)
        for (response in invalid) {
            val transport = FakeTransport().also { it.responses += response }
            assertThrows(ChannelException::class.java) { WifiChannel(state, transport).readSnapshot(0) }
        }
        val replayTransport = FakeTransport().also { it.reply(200, blob, snapshotHeaders(blob, "pc-fixture", 7)) }
        assertThrows(ChannelException::class.java) { WifiChannel(state, replayTransport).readSnapshot(7) }
    }

    @Test
    fun `activation and refresh verify signed access and exact request contract`() {
        val state = relayState()
        val now = Instant.parse("2026-12-23T12:00:00Z")
        val installId = "00000000-0000-4000-8000-000000000001"
        val license = Fixtures.signed("license_active.json").readText()
        val role = Fixtures.signed("role.json").readText()
        val transport = FakeTransport().also {
            it.reply(200, licenseResponse(license, role))
            it.reply(200, licenseResponse(license, null))
        }

        // Fixture имеет фиксированный install_id; state с тем же ID создаётся только внутри теста.
        val activationState = PairingState(
            installId,
            state.nodeId,
            Base64.getUrlEncoder().withoutPadding().encodeToString(firmKey().raw),
            state.relay,
            ACTIVATION,
        )
        val activated = RelayClient(activationState, transport).activate(now)
        val refreshed = RelayClient(activationState, transport).refreshLicense(now)

        assertEquals(installId, activated.license.installId)
        assertEquals(installId, activated.role!!.primary)
        assertNull(refreshed.role)
        assertEquals(listOf("/api/activate", "/api/license"), transport.calls.map { it.request.url.path })
        for (call in transport.calls) {
            assertNull(call.request.headers["Authorization"])
            assertNull(call.request.headers["X-CourtMon-Install-Id"])
            val body = Json.parseToJsonElement(String(call.request.body!!, Charsets.UTF_8)).jsonObject
            assertEquals(ACTIVATION, body["key"]!!.jsonPrimitive.content)
            assertEquals(installId, body["install_id"]!!.jsonPrimitive.content)
            assertEquals("Android", body["machine_info"]!!.jsonObject["platform"]!!.jsonPrimitive.content)
            assertEquals(state.nodeId, body["machine_info"]!!.jsonObject["node_id"]!!.jsonPrimitive.content)
        }
    }

    @Test
    fun `invalid signed role or license is rejected instead of becoming missing role`() {
        val base = relayState()
        val installId = "00000000-0000-4000-8000-000000000001"
        val state = PairingState(
            installId,
            base.nodeId,
            Base64.getUrlEncoder().withoutPadding().encodeToString(firmKey().raw),
            base.relay,
            ACTIVATION,
        )
        val license = Fixtures.signed("license_active.json").readText()
        val transport = FakeTransport().also {
            it.reply(200, licenseResponse(license, Fixtures.signed("role_other_firm.json").readText()))
            it.reply(200, licenseResponse(license.replace("2027-01-22", "2037-01-22"), null))
        }
        val client = RelayClient(state, transport)
        val now = Instant.parse("2026-12-23T12:00:00Z")

        repeat(2) {
            val error = assertThrows(ChannelException::class.java) { client.refreshLicense(now) }
            assertEquals(ChannelErrorKind.INVALID_LICENSE, error.kind)
        }
        assertEquals(2, transport.calls.size)
    }

    private fun licenseResponse(license: String, role: String?): String = buildJsonObject {
        put("license", license)
        role?.let { put("role", it) }
    }.toString()

    private fun relayState(): PairingState {
        val pair = PairInfo.parse(
            "courtmon://pair?k=$KEY_URL&v=2&r=https%3A%2F%2Frelay.example&a=$ACTIVATION",
        )
        return PairingState.fresh().withPairing(pair, null)
    }

    private fun wifiState(): PairingState {
        val pair = PairInfo.parse(
            "courtmon://pair?k=$KEY_URL&v=2&h=https%3A%2F%2Flocal.test%3A9443" +
                "&o=${"ab".repeat(16)}&fp=${"11".repeat(32)}&n=pc-fixture",
        )
        return PairingState.fresh().withPairing(pair, WIFI_TOKEN)
    }

    private fun firmKey(): SyncKey = SyncKey.fromBase64Url(KEY_URL)

    private fun snapshotBlob(): ByteArray {
        val name = Fixtures.manifest()["snapshot"]!!.jsonObject["file"]!!.jsonPrimitive.content
        return Fixtures.shared(name).readBytes()
    }

    private fun snapshotResponse(
        blob: ByteArray,
        node: String = "pc-fixture",
        serverSequence: Long = 7,
        sha: String = sha256(blob),
        encoded: String = Base64.getEncoder().encodeToString(blob),
    ): String = buildJsonObject {
        putJsonArray("items") {
            addJsonObject {
                put("node_id", node)
                put("server_seq", serverSequence)
                put("blob_b64", encoded)
                put("sha256", sha)
            }
        }
    }.toString()

    private fun snapshotHeaders(blob: ByteArray, node: String, sequence: Long): Map<String, List<String>> = mapOf(
        "Content-Type" to listOf("application/octet-stream"),
        "X-CourtMon-Node" to listOf(node),
        "X-CourtMon-Snapshot-Seq" to listOf(sequence.toString()),
        "X-CourtMon-SHA256" to listOf(sha256(blob)),
    )

    private fun sha256(blob: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(blob).toHex()

    private class MemoryStorage : BlobStorage {
        private var bytes: ByteArray? = null
        override fun read(): ByteArray? = bytes?.copyOf()
        override fun write(blob: ByteArray) { bytes = blob.copyOf() }
    }

    private class FakeTransport : HttpTransport {
        data class Call(val request: HttpRequest, val limit: Int)
        val calls = mutableListOf<Call>()
        val responses = ArrayDeque<HttpResponse>()

        fun reply(status: Int, body: String, headers: Map<String, List<String>> = emptyMap()) {
            reply(status, body.toByteArray(), headers)
        }

        fun reply(status: Int, body: ByteArray = ByteArray(0), headers: Map<String, List<String>> = emptyMap()) {
            responses += HttpResponse(status, headers, body)
        }

        override fun execute(request: HttpRequest, maxResponseBytes: Int): HttpResponse {
            calls += Call(request, maxResponseBytes)
            return responses.removeFirst()
        }
    }

    companion object {
        private const val KEY_URL = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        private const val ACTIVATION = "activation-secret-never-log"
        private const val WIFI_TOKEN = "wifi-pair-token-secret-never-log-32"
    }
}
