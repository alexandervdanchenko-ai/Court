package ru.danchenko.courtmonitor.core

import java.util.UUID
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull

@Serializable
data class PendingEdit(
    val q: Long,
    val eid: String,
    val ts: Long,
    val table: String,
    val gid: String,
    @SerialName("case_gid") val caseGid: String? = null,
    val values: JsonObject = JsonObject(emptyMap()),
    val deleted: Boolean = false,
)

@Serializable
internal data class PendingOverlayData(
    val v: Int,
    @SerialName("node_id") val nodeId: String,
    val edits: List<PendingEdit>,
)

/**
 * Зашифрованные локальные правки поверх проверенного снимка. Outbox и overlay — два atomic blob:
 * после сбоя между ними reconcile восстанавливает отсутствующий overlay из sealed outbox entry.
 * Transport ACK не удаляет PendingEdit: только валидный v2-снимок с applied q/command_id.
 */
class PendingOverlayStore(
    private val storage: BlobStorage,
    private val nodeId: String,
    private val key: SyncKey,
) {
    private var state: PendingOverlayData

    init {
        if (!PairInfo.validNode(nodeId)) throw CoreException.badData("идентификатор узла pending")
        state = readState()
    }

    @Synchronized fun count(): Int = state.edits.size
    @Synchronized fun edits(): List<PendingEdit> = state.edits.toList()

    /** Сначала сохраняется неизменный outbox entry, затем его точный sealed payload попадает в overlay. */
    @Synchronized
    fun enqueueEdit(
        outbox: RelayOutbox,
        table: String,
        gid: String,
        values: JsonObject,
        delete: Boolean = false,
        caseGid: String? = null,
    ): RelayQueuedEntry {
        val queued = outbox.enqueueEdit(table, gid, values, delete, caseGid, key)
        stage(queued)
        return queued
    }

    @Synchronized
    fun enqueueCommand(outbox: RelayOutbox, commandId: String, kind: String, args: String): RelayQueuedEntry {
        val queued = outbox.enqueueCommand(commandId, kind, args, key)
        stage(queued)
        return queued
    }

    @Synchronized
    fun stage(queued: RelayQueuedEntry): PendingEdit {
        val edit = decode(queued)
        val updated = merge(state.edits, listOf(edit))
        if (updated != state.edits) {
            persist(state.copy(edits = updated))
            state = state.copy(edits = updated)
        }
        return edit
    }

    /** Восстанавливает записи, если процесс остановился между atomic outbox и atomic overlay. */
    @Synchronized
    fun reconcile(queued: List<RelayQueuedEntry>): Int {
        val recovered = queued.map(::decode)
        val updated = merge(state.edits, recovered)
        val added = updated.size - state.edits.size
        if (updated != state.edits) {
            persist(state.copy(edits = updated))
            state = state.copy(edits = updated)
        }
        return added
    }

    /** Повторный и v1-снимок ничего не подтверждают; сетевой ACK сюда не передаётся. */
    @Synchronized
    fun prune(base: VerifiedSnapshot): Int {
        val remaining = state.edits.filterNot { edit ->
            if (edit.table == "remote_commands") {
                PendingPolicy.shouldPruneCommand(base.snapshot, base.stamp, edit.gid)
            } else {
                PendingPolicy.shouldPruneEdit(base.snapshot, base.stamp, nodeId, edit.q)
            }
        }
        val removed = state.edits.size - remaining.size
        if (remaining != state.edits) {
            persist(state.copy(edits = remaining))
            state = state.copy(edits = remaining)
        }
        return removed
    }

    @Synchronized
    fun present(base: VerifiedSnapshot): VerifiedSnapshot {
        prune(base)
        return overlay(base)
    }

    /** Возвращает копию; persistent applied snapshot остаётся неизменным и проверенным. */
    @Synchronized
    fun overlay(base: VerifiedSnapshot): VerifiedSnapshot {
        var snapshot = base.snapshot
        for (edit in state.edits) {
            snapshot = when (edit.table) {
                "cases" -> overlayCase(snapshot, edit)
                "hearing_plan" -> overlayPlan(snapshot, edit)
                "deadlines" -> overlayDeadline(snapshot, edit)
                "writs" -> overlayWrit(snapshot, edit)
                "remote_commands" -> overlayCommand(snapshot, edit)
                else -> snapshot
            }
        }
        return VerifiedSnapshot(snapshot, base.stamp)
    }

    @Synchronized
    fun reset() {
        if (state.edits.isNotEmpty()) {
            persist(state.copy(edits = emptyList()))
            state = state.copy(edits = emptyList())
        }
    }

    private fun decode(queued: RelayQueuedEntry): PendingEdit {
        try {
            val record = key.readJournalLine(queued.data)
            val table = requiredText(record, "t")
            val gid = requiredText(record, "g")
            val eid = requiredText(record, "eid")
            val author = requiredText(record, "n")
            val q = record["q"]?.jsonPrimitive?.longOrNull
            val ts = record["ts"]?.jsonPrimitive?.longOrNull
            if (queued.nodeId != nodeId || queued.eid != eid || queued.q != q || queued.ts != ts ||
                author != nodeId || table.isBlank() || table.length > 80 || gid.isBlank() || gid.length > 128
            ) throw CoreException.badData("pending не совпадает с outbox")
            val isCommand = table == "remote_commands"
            if (isCommand != (queued.commandId != null) || (isCommand && gid != queued.commandId) ||
                (isCommand && q != 0L) || (!isCommand && (q == null || q <= 0L))
            ) throw CoreException.badData("позиция pending")
            val deleted = record["d"]?.let { it.jsonPrimitive.intOrNull == 1 } ?: false
            if (record.containsKey("d") && !deleted) throw CoreException.badData("признак удаления pending")
            if (deleted && record.containsKey("v")) throw CoreException.badData("удаление pending")
            val values = if (deleted) JsonObject(emptyMap()) else
                record["v"] as? JsonObject ?: throw CoreException.badData("значения pending")
            return PendingEdit(q, eid, ts, table, gid, queued.caseGid, values, deleted)
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("запись pending повреждена")
        }
    }

    private fun requiredText(record: JsonObject, name: String): String =
        record[name]?.jsonPrimitive?.contentOrNull ?: throw CoreException.badData("поле pending $name")

    private fun merge(current: List<PendingEdit>, incoming: List<PendingEdit>): List<PendingEdit> {
        var merged = current
        for (edit in incoming) {
            val sameEid = merged.firstOrNull { it.eid == edit.eid }
            if (sameEid != null) {
                if (sameEid != edit) throw CoreException.badData("конфликт eid pending")
                continue
            }
            if ((edit.q > 0 && merged.any { it.q == edit.q }) || merged.any { it.ts == edit.ts } ||
                (edit.table == "remote_commands" && merged.any {
                    it.table == "remote_commands" && it.gid == edit.gid
                })
            ) throw CoreException.badData("конфликт позиции pending")
            merged = merged + edit
        }
        return merged.sortedBy { it.ts }
    }

    private fun readState(): PendingOverlayData {
        try {
            val blob = storage.read() ?: return PendingOverlayData(VERSION, nodeId, emptyList())
            if (blob.isEmpty() || blob.size > MAX_STATE_BYTES) throw CoreException.badData("размер pending")
            val plaintext = key.open(blob)
            if (plaintext.isEmpty() || plaintext.size > MAX_PLAINTEXT_BYTES) {
                throw CoreException.badData("размер pending")
            }
            val decoded = PersistentJson.json.decodeFromString(
                PendingOverlayData.serializer(), String(plaintext, Charsets.UTF_8),
            )
            validate(decoded)
            if (!plaintext.contentEquals(encode(decoded))) throw CoreException.badData("неканонический pending")
            return decoded
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("pending overlay повреждён")
        }
    }

    private fun persist(updated: PendingOverlayData) {
        try {
            val blob = key.seal(encode(updated))
            if (blob.size > MAX_STATE_BYTES) throw CoreException.badData("размер pending")
            storage.write(blob)
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("сохранение pending overlay")
        }
    }

    private fun encode(value: PendingOverlayData): ByteArray {
        validate(value)
        return PersistentJson.bytes(PersistentJson.json.encodeToJsonElement(PendingOverlayData.serializer(), value))
            .also { if (it.size > MAX_PLAINTEXT_BYTES) throw CoreException.badData("размер pending") }
    }

    private fun validate(value: PendingOverlayData) {
        val valid = value.edits.all { edit ->
            validUuid(edit.eid) && edit.ts > 0 && edit.table.isNotBlank() && edit.table.length <= 80 &&
                edit.gid.isNotBlank() && edit.gid.length <= 128 &&
                edit.caseGid?.let { it.isNotBlank() && it.length <= 128 } != false &&
                if (edit.table == "remote_commands") {
                    edit.q == 0L && edit.caseGid == null
                } else {
                    edit.q > 0
                }
        }
        val journals = value.edits.filter { it.table != "remote_commands" }
        val commands = value.edits.filter { it.table == "remote_commands" }
        if (value.v != VERSION || value.nodeId != nodeId || value.edits.size > MAX_EDITS || !valid ||
            value.edits.map { it.eid }.distinct().size != value.edits.size ||
            value.edits.map { it.ts }.distinct().size != value.edits.size ||
            value.edits.zipWithNext().any { (a, b) -> a.ts >= b.ts } ||
            journals.map { it.q }.distinct().size != journals.size ||
            commands.map { it.gid }.distinct().size != commands.size
        ) throw CoreException.badData("pending overlay повреждён")
    }

    private fun overlayCase(snapshot: MobileSnapshot, edit: PendingEdit): MobileSnapshot {
        val index = snapshot.cases.indexOfFirst { it.g == edit.gid }
        if (index < 0) return snapshot
        var case = snapshot.cases[index]
        text(edit.values, "notes")?.let { case = case.copy(notes = it) }
        text(edit.values, "client")?.let { case = case.copy(client = it) }
        text(edit.values, "status")?.let { case = case.copy(status = it) }
        text(edit.values, "state")?.let { case = case.copy(state = it) }
        text(edit.values, "opponent")?.let { case = case.copy(opponent = it) }
        number(edit.values, "monitored")?.let { case = case.copy(monitored = it) }
        val cases = snapshot.cases.toMutableList()
        cases[index] = case
        return snapshot.copy(cases = cases)
    }

    private fun overlayPlan(snapshot: MobileSnapshot, edit: PendingEdit): MobileSnapshot {
        val caseIndex = snapshot.cases.indexOfFirst { it.g == edit.caseGid }
        if (caseIndex < 0) return snapshot
        val plan = snapshot.cases[caseIndex].plan.orEmpty().toMutableList()
        if (edit.deleted) {
            plan.removeAll { it.g == edit.gid }
        } else {
            val index = plan.indexOfFirst { it.g == edit.gid }
            if (index >= 0) {
                flag(edit.values, "done")?.let { plan[index] = plan[index].copy(done = it) }
            } else {
                plan += MobileSnapshot.PlanItem(
                    g = edit.gid,
                    kind = text(edit.values, "kind"),
                    text = text(edit.values, "text"),
                    due = text(edit.values, "due"),
                    hearing = text(edit.values, "hearing"),
                    done = flag(edit.values, "done") ?: false,
                    source = "телефон",
                )
            }
        }
        return replaceCase(snapshot, caseIndex, snapshot.cases[caseIndex].copy(plan = plan))
    }

    private fun overlayDeadline(snapshot: MobileSnapshot, edit: PendingEdit): MobileSnapshot {
        val caseIndex = snapshot.cases.indexOfFirst { it.g == edit.caseGid }
        if (caseIndex < 0) return snapshot
        val deadlines = snapshot.cases[caseIndex].deadlines.orEmpty().toMutableList()
        val index = deadlines.indexOfFirst { it.g == edit.gid }
        if (index < 0) return snapshot
        flag(edit.values, "done")?.let { deadlines[index] = deadlines[index].copy(done = it) }
        return replaceCase(snapshot, caseIndex, snapshot.cases[caseIndex].copy(deadlines = deadlines))
    }

    private fun overlayWrit(snapshot: MobileSnapshot, edit: PendingEdit): MobileSnapshot {
        val caseIndex = snapshot.cases.indexOfFirst { it.g == edit.caseGid }
        if (caseIndex < 0 || snapshot.cases[caseIndex].writs?.any { it.g == edit.gid } == true) return snapshot
        val writs = snapshot.cases[caseIndex].writs.orEmpty().toMutableList()
        writs += MobileSnapshot.WritRecord(
            g = edit.gid,
            kind = text(edit.values, "kind"),
            source = "телефон",
            requested = text(edit.values, "requested"),
            way = text(edit.values, "request_way"),
            ref = text(edit.values, "request_ref"),
            issued = text(edit.values, "issued"),
            number = text(edit.values, "number"),
            recipient = text(edit.values, "recipient"),
            sent = text(edit.values, "sent"),
            received = text(edit.values, "received"),
            note = text(edit.values, "note"),
        )
        return replaceCase(snapshot, caseIndex, snapshot.cases[caseIndex].copy(writs = writs))
    }

    private fun overlayCommand(snapshot: MobileSnapshot, edit: PendingEdit): MobileSnapshot {
        if (snapshot.commands?.any { it.g == edit.gid } == true) return snapshot
        val commands = snapshot.commands.orEmpty().toMutableList()
        commands.add(0, MobileSnapshot.Command(
            g = edit.gid,
            kind = text(edit.values, "kind"),
            args = text(edit.values, "args"),
            status = "отправлена",
            result = "ждёт компьютера",
            created = text(edit.values, "created_at"),
        ))
        return snapshot.copy(commands = commands)
    }

    private fun replaceCase(snapshot: MobileSnapshot, index: Int, case: MobileSnapshot.CaseRecord): MobileSnapshot {
        val cases = snapshot.cases.toMutableList()
        cases[index] = case
        return snapshot.copy(cases = cases)
    }

    private fun text(values: JsonObject, name: String): String? = values[name]?.jsonPrimitive?.contentOrNull
    private fun number(values: JsonObject, name: String): Int? = values[name]?.jsonPrimitive?.intOrNull

    private fun flag(values: JsonObject, name: String): Boolean? {
        val value = values[name]?.jsonPrimitive ?: return null
        value.booleanOrNull?.let { return it }
        return when (value.intOrNull) {
            0 -> false
            1 -> true
            else -> null
        }
    }

    companion object {
        const val VERSION = 1
        const val MAX_EDITS = 10_000
        const val MAX_PLAINTEXT_BYTES = 16 * 1024 * 1024
        const val MAX_STATE_BYTES = MAX_PLAINTEXT_BYTES + 1024

        private fun validUuid(value: String): Boolean = try {
            UUID.fromString(value).toString() == value
        } catch (_: IllegalArgumentException) {
            false
        }
    }
}
