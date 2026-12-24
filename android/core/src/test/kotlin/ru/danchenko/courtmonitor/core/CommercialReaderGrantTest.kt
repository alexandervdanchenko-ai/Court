package ru.danchenko.courtmonitor.core

import java.io.File
import java.net.URLEncoder
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

class CommercialReaderGrantTest {
    private val fixture = Json.parseToJsonElement(File(System.getProperty("courtmon.legacyFixtures"),
        "personal_v3.json").readText(Charsets.UTF_8)).jsonObject
    private val code = fixture["code"]!!.jsonPrimitive.content
    private val origin = fixture["origin"]!!.jsonPrimitive.content
    private val now = fixture["now"]!!.jsonPrimitive.content.toLong()
    private val envelope = fixture["envelope"]!!.jsonObject

    @Test fun `feature and exact HTTPS origin required and LAN old firm rejected before transport`() {
        assertTrue(CommercialReaderGrant.available(true, origin))
        for (invalid in listOf("", "http://relay.example", "https://127.0.0.1:8080", "https://host.local",
            "https://relay.example/api", "https://user@relay.example"))
            assertFalse(CommercialReaderGrant.available(true, invalid))
        assertFalse(CommercialReaderGrant.available(false, origin))
        val oldFirm = "courtmon://pair?v=2&k=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
        val lan = code.replace("v=3", "v=4").replace(Regex("r=[^&]+"),
            "r=" + URLEncoder.encode("https://192.168.10.2:5555", "UTF-8")).replace("ps1_", "pq1_") + "&fp=" + "a".repeat(64)
        assertTrue(PersonalReaderPair.parse(lan, "").isLan)
        for ((enabled, url, input) in listOf(Triple(false, origin, code), Triple(true, "", code),
            Triple(true, "https://other.invalid", code), Triple(true, origin, oldFirm), Triple(true, origin, lan))) {
            val e = assertThrows(PersonalReadException::class.java) { CommercialReaderGrant.admit(enabled, url, input) }
            assertEquals(PersonalReadKind.INVALID_PAIR, e.kind)
        }
    }

    private fun transport(status: Int = 200, body: JsonObject = envelope, verify: (HttpRequest) -> Unit = {}) =
        object : HttpTransport {
            override fun execute(request: HttpRequest, maxResponseBytes: Int): HttpResponse {
                verify(request)
                return HttpResponse(status, mapOf("Content-Type" to listOf("application/json")),
                    body.toString().toByteArray(Charsets.UTF_8))
            }
        }

    @Test fun `only one GET for account mobile reader and no detail or command scope`() {
        val grant = CommercialReaderGrant.admit(true, origin, code)
        assertFalse(grant.toString().contains(code))
        var calls = 0
        val result = grant.read(null, transport { request ->
            calls++
            assertEquals("GET", request.method)
            assertEquals("/api/sync/snapshot", request.url.path)
            assertEquals("node_id=p-synthetic-node&after=0", request.url.query)
            assertTrue(request.headers["Authorization"]!!.startsWith("Bearer ps1_"))
            assertNotNull(request.headers["X-CourtMon-Install-Id"])
            assertNull(request.headers["X-CourtMon-Snapshot-Schema"])
            assertNull(request.body)
            assertFalse(request.url.toString().contains("ps1_"))
        }) { now }
        assertEquals(1, calls)
        assertFalse(result.localOnly)
        assertNull(result.pairingCode)
        val case = result.snapshot!!.cases.single()
        assertEquals("SYN_CASE", case.number)
        assertNull(case.caseRef); assertNull(case.publicUrl); assertNull(case.uid); assertNull(case.details)
        assertEquals(result.cursor, grant.read(result.cursor, transport()) { now }.cursor)
    }

    @Test fun `revocation invalid payload rollback and expired view fail closed`() {
        val grant = CommercialReaderGrant.admit(true, origin, code)
        val result = grant.read(null, transport()) { now }
        assertTrue(CommercialReaderDisplayPolicy.state(result, now) in setOf(CommercialReaderDisplay.CURRENT, CommercialReaderDisplay.STALE))
        assertEquals(CommercialReaderDisplay.HIDDEN, CommercialReaderDisplayPolicy.state(result, now + 301))
        assertEquals(CommercialReaderDisplay.HIDDEN, CommercialReaderDisplayPolicy.state(result.copy(localOnly = true), now))
        assertEquals(CommercialReaderDisplay.HIDDEN, CommercialReaderDisplayPolicy.state(null, now))
        val stale = result.copy(snapshot = result.snapshot!!.copy(generated = now - 3601))
        assertEquals(CommercialReaderDisplay.STALE, CommercialReaderDisplayPolicy.state(stale, now))
        assertEquals(CommercialReaderDisplay.NO_SNAPSHOT, CommercialReaderDisplayPolicy.state(result.copy(snapshot = null, cursor = null), now))
        for (status in listOf(401, 403, 429, 302))
            assertThrows(PersonalReadException::class.java) { grant.read(result.cursor, transport(status)) { now } }
        assertThrows(PersonalReadException::class.java) { grant.read(null, transport(body = JsonObject(emptyMap()))) { now } }
        assertThrows(PersonalReadException::class.java) {
            grant.read(result.cursor!!.copy(sequence = result.cursor.sequence + 1), transport()) { now }
        }
    }
}
