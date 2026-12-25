package ru.danchenko.courtmonitor.core

import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.Assert.*
import org.junit.Test

class SharedLinkPageReceiverTest {
    private val gate = SharedLinkPageReceiver.Admission(
        "1".repeat(64), 1, "2".repeat(64), "3".repeat(64), "4".repeat(64), 1000, 1900, true)
    private val a = "https://www.mos-gorsud.ru/mgs/services/cases/appeal-civil/details/00000000-0000-0000-0000-000000000001"
    private val b = "https://kad.arbitr.ru/Card/00000000-0000-0000-0000-000000000002"
    private val c = "https://www.vsrf.ru/lk/practice/claims/300000000"
    private val next = "a".repeat(64)
    private val next2 = "b".repeat(64)
    private val snapshot = "9".repeat(32)
    private fun digest(n: Int) = n.toString(16).padStart(64, '0')
    private fun page(
        offset: Long = 0, links: List<String> = listOf(a), total: Long = links.size.toLong(),
        rev: Long = total, complete: Boolean = offset + links.size == total,
        successor: String? = null, id: String = snapshot,
    ): JsonObject = JsonObject(mapOf(
        "snapshot" to JsonPrimitive(id), "revision" to JsonPrimitive(rev), "offset" to JsonPrimitive(offset),
        "total" to JsonPrimitive(total), "links" to JsonArray(links.map(::JsonPrimitive)),
        "complete" to JsonPrimitive(complete), "next" to (successor?.let(::JsonPrimitive) ?: JsonNull)))
    private fun reply(
        page: JsonObject, cursor: String? = null, n: Int = 1,
        admission: SharedLinkPageReceiver.Admission = gate, replyTo: String = digest(n),
    ): SharedLinkPageReceiver.VerifiedReply {
        val body = PersistentJson.bytes(JsonObject(mapOf("reply_to" to JsonPrimitive(replyTo), "result" to page)))
        return SharedLinkPageReceiver.VerifiedReply(admission, cursor, digest(n), body)
    }
    private fun read(
        prior: SharedLinkPageReceiver.View? = null,
        current: () -> SharedLinkPageReceiver.Admission? = { gate },
        now: () -> Long = { 1100L },
        fetch: (String?) -> SharedLinkPageReceiver.VerifiedReply,
    ) = SharedLinkPageReceiver.readComplete(gate, current, now, prior, fetch)

    @Test fun exactReferenceEnvelopeAndIdempotentView() {
        // Python admincenter.keys.canonical output for page/1 response; actual
        // ciphertext/request proof is tested separately, never replaced here.
        val raw = """{"reply_to":"${digest(1)}","result":{"complete":true,"links":["$a"],"next":null,"offset":0,"revision":1,"snapshot":"$snapshot","total":1}}"""
        val first = read { cursor -> assertNull(cursor); SharedLinkPageReceiver.VerifiedReply(gate,null,digest(1),raw.toByteArray()) }
        assertEquals(listOf(a), first.view.links)
        assertEquals(listOf(a), first.added)
        assertTrue(first.removed.isEmpty())
        val same = read(first.view) { reply(page(), n=2) }
        assertTrue(same.added.isEmpty() && same.removed.isEmpty())
    }

    @Test fun pagesProduceSortedAdvisoryDeltaOnlyAfterComplete() {
        val prior = read { reply(page(links=listOf(a,b), rev=2)) }.view
        val updated = read(prior) { cursor ->
            if(cursor==null) reply(page(links=listOf(c),total=2,rev=4,successor=next))
            else { assertEquals(next,cursor); reply(page(1L,listOf(b),2,4),cursor,n=2) }
        }
        assertEquals(listOf(b,c).sorted(),updated.view.links)
        assertEquals(listOf(c),updated.added)
        assertEquals(listOf(a),updated.removed)
        assertEquals(listOf(a,b).sorted(),prior.links)
    }

    @Test fun rejectsWrongAuthorityBeforeDuringAndAtRelease() {
        for (invalid in listOf(
            gate.copy(consent=false),gate.copy(role=0),gate.copy(accountScope="5".repeat(64)),
            gate.copy(sessionDigest="5".repeat(64)),gate.copy(deviceDigest="5".repeat(64)),
            gate.copy(generation="5".repeat(64)),gate.copy(expires=1899),
        )) {
            assertThrows(IllegalArgumentException::class.java) { read(current={invalid}) { fail("must not fetch"); reply(page()) } }
            assertThrows(IllegalArgumentException::class.java) { read { reply(page(),admission=invalid) } }
        }
        var active: SharedLinkPageReceiver.Admission?=gate
        val prior = read { reply(page()) }.view
        assertThrows(IllegalArgumentException::class.java) {
            read(prior,current={active}) {
                if(it==null) reply(page(links=listOf(a),total=2,rev=2,successor=next))
                else { active=null;reply(page(1,listOf(b),2,2),it,n=2) }
            }
        }
        var checks=0
        assertThrows(IllegalArgumentException::class.java) {
            read(current={if(++checks>=4)null else gate}) { reply(page()) }
        }
        assertEquals(listOf(a),prior.links)
    }

    @Test fun expiryClockRollbackAndForeignPriorCannotPublish() {
        var time=1100L
        assertThrows(IllegalArgumentException::class.java) { read(now={time}) { time=1900;reply(page()) } }
        time=1100
        assertThrows(IllegalArgumentException::class.java) { read(now={time}) { time=1099;reply(page()) } }
        val foreign=SharedLinkPageReceiver.View("9".repeat(64),0,emptyList())
        assertThrows(IllegalArgumentException::class.java) { read(foreign) { fail("foreign prior");reply(page()) } }
        assertThrows(IllegalArgumentException::class.java) {
            SharedLinkPageReceiver.readComplete(gate.copy(expires=1901),{gate},{1100L},null) { reply(page()) }
        }
    }

    @Test fun malformedMixedDuplicateReplayedPageOrCursorIsRejected() {
        val corrupt = listOf(
            page(0,listOf(b),2,2), page(1,listOf(a),2,2),
            page(1,listOf(b),2,2,id="8".repeat(32)),page(1,listOf(b),2,3),
            page(1,listOf(b),3,3,successor=next2),page(1,listOf(b),2,2,complete=false),
            page(1,listOf(b),2,2,successor=next2),
        )
        for (bad in corrupt) assertThrows(IllegalArgumentException::class.java) {
            read { if(it==null)reply(page(links=listOf(a),total=2,rev=2,successor=next)) else reply(bad,it,n=2) }
        }
        for (bad in listOf(
            reply(page(1,listOf(b),2,2),next,n=1),reply(page(1,listOf(b),2,2),next2,n=2),
            reply(page(1,listOf(b),2,2),next,n=2,replyTo=digest(8))
        )) assertThrows(IllegalArgumentException::class.java) {
            read { if(it==null)reply(page(links=listOf(a),total=2,rev=2,successor=next)) else bad }
        }
        assertThrows(IllegalArgumentException::class.java) {
            read { cursor -> when(cursor) {
                null -> reply(page(links=listOf(a),total=3,rev=3,successor=next))
                next -> reply(page(1,listOf(b),3,3,successor=next),next,n=2)
                else -> throw AssertionError("duplicate cursor")
            } }
        }
    }

    @Test fun staleRevisionAndEqualRevisionConflictDoNotClearPrior() {
        val prior=read { reply(page(links=listOf(a),rev=4)) }.view
        assertThrows(IllegalArgumentException::class.java) { read(prior) { reply(page(links=listOf(a),rev=3)) } }
        assertThrows(IllegalArgumentException::class.java) { read(prior) { reply(page(links=listOf(b),rev=4)) } }
        assertThrows(IllegalStateException::class.java) {
            read(prior) { if(it==null)reply(page(links=listOf(b),total=2,rev=5,successor=next)) else error("synthetic disconnect") }
        }
        assertEquals(listOf(a),prior.links)
    }

    @Test fun canonicalLinksAreNotFetchPermissionsOrPrivateFields() {
        val valid=listOf(a,b,c,
            "https://demo.mo.sudrf.ru/modules.php?case_id=0001&name=sud_delo&name_op=case&srv_num=1",
            "https://demo--mo.sudrf.ru/modules.php?_uid=ABCDEF0123456789ABCDEF0123456789&name=sud_delo&name_op=case&srv_num=12345678901234567890",
            "https://demo.mo.sudrf.ru/modules.php?_deloId=2&_new=1&case_id=1&name=sud_delo&name_op=case&srv_num=1")
        valid.forEach { assertTrue(it,SharedLinkPageReceiver.canonicalWireLink(it)) }
        val invalid=listOf("$a?participant=training","http://"+a.removePrefix("https://"),
            b.replace("000000000002","00000000000A"),"$c#fragment",
            a.replace("www.mos-gorsud.ru","evil.invalid"),a.replace("www.mos-gorsud.ru","www.mos-gorsud.ru@evil.invalid"),
            "https://demo.mo.sudrf.ru/modules.php?case_id=1&name=sud_delo&name_op=case&srv_num=1&token=dummy",
            "https://demo.mo.sudrf.ru/modules.php?name=sud_delo&name_op=case&case_id=1&srv_num=1",
            "https://demo.mo.sudrf.ru/modules.php?case_id=1&case_id=2&name=sud_delo&name_op=case&srv_num=1",
            "https://demo.mo.sudrf.ru/modules.php?case_id=1&name=sud_delo&name_op=case&new=3&srv_num=1",
            "https://www.mos-gorsud.ru/lk/docs/list")
        invalid.forEach { assertFalse(it,SharedLinkPageReceiver.canonicalWireLink(it)) }
        for (field in listOf("notes","documents","token","participants","calendar")) {
            assertThrows(IllegalArgumentException::class.java) { read { reply(JsonObject(page()+mapOf(field to JsonPrimitive("synthetic")))) } }
        }
    }

    @Test fun duplicateJsonFieldsOversizeAndNestingFailBeforeRelease() {
        val raw=PersistentJson.bytes(JsonObject(mapOf("reply_to" to JsonPrimitive(digest(1)),"result" to page()))).toString(Charsets.UTF_8)
        val invalid=listOf(raw.replace("\"offset\":0","\"offset\":0,\"offset\":0"),
            raw.replace("\"revision\":1","\"revision\":\"1\""),
            raw.replace("\"complete\":true","\"complete\":1"),
            raw.replace("\"total\":1","\"total\":9223372036854775808"),
            raw.replace("\"links\":[","\"links\":[["),
            " ".repeat(512*1024+1))
        invalid.forEach { body -> assertThrows(IllegalArgumentException::class.java) {
            read { SharedLinkPageReceiver.VerifiedReply(gate,null,digest(1),body.toByteArray()) }
        } }
        assertThrows(IllegalArgumentException::class.java) {
            read { reply(page(links=List(2049) { a })) }
        }
    }

    @Test fun noRegistryCountLimitAndEmptySnapshotAdvisoryRemoval() {
        val urls=(1..16579).map { "https://www.vsrf.ru/lk/practice/claims/$it" }
        var offset=0
        var n=1
        val view=read { cursor ->
            val end=minOf(offset+2048,urls.size)
            val work=page(offset.toLong(),urls.subList(offset,end),urls.size.toLong(),urls.size.toLong(),
                successor=if(end==urls.size)null else digest(n+100))
            offset=end
            reply(work,cursor,n++)
        }.view
        assertEquals(16579,view.links.size)
        val empty=read(view) { reply(page(links=emptyList(),total=0,rev=33158)) }
        assertTrue(empty.view.links.isEmpty())
        assertEquals(16579,empty.removed.size)
        assertEquals(16579,view.links.size)
    }
}
