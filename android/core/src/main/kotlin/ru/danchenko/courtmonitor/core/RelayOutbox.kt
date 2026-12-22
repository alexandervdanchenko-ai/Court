package ru.danchenko.courtmonitor.core

import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.UUID
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray

@Serializable
data class RelayQueuedEntry(
    val q: Long,
    val eid: String,
    val ts: Long,
    val n: String,
    val data: String,
    @SerialName("commandID") val commandId: String? = null,
    @SerialName("case_gid") val caseGid: String? = null,
)

@Serializable
enum class RelayPacketKind {
    @SerialName("journal") JOURNAL,
    @SerialName("command") COMMAND,
}

/** Неизменяемый пакет из одной записи. Точные body bytes сохраняются до первого сетевого вызова. */
class RelayPacket internal constructor(
    val id: String,
    val kind: RelayPacketKind,
    val entry: RelayQueuedEntry,
    val baseSeq: Long,
    private val bodyBytes: ByteArray,
) {
    val body: ByteArray get() = bodyBytes.copyOf()
    val idempotencyKey: String get() = if (kind == RelayPacketKind.COMMAND) entry.commandId.orEmpty() else id

    override fun equals(other: Any?): Boolean = other is RelayPacket &&
        id == other.id && kind == other.kind && entry == other.entry && baseSeq == other.baseSeq &&
        bodyBytes.contentEquals(other.bodyBytes)

    override fun hashCode(): Int = 31 * (31 * (31 * (31 * id.hashCode() + kind.hashCode()) + entry.hashCode()) + baseSeq.hashCode()) + bodyBytes.contentHashCode()

    override fun toString(): String = "RelayPacket(id=$id, kind=$kind, baseSeq=$baseSeq)"
}

@Serializable
internal data class RelayPacketData(
    val id: String,
    val kind: RelayPacketKind,
    val entry: RelayQueuedEntry,
    @SerialName("base_seq") val baseSeq: Long,
    val body: String,
) {
    fun toPacket(): RelayPacket = RelayPacket(
        id = id,
        kind = kind,
        entry = entry,
        baseSeq = baseSeq,
        bodyBytes = StrictBase64.decode(body, RelayOutbox.MAX_BODY_BYTES),
    )
}

@Serializable
internal data class RelayOutboxStateData(
    val v: Int,
    @SerialName("node_id") val nodeId: String,
    @SerialName("next_q") val nextQ: Long,
    @SerialName("base_seq") val baseSeq: Long,
    @SerialName("last_ts") val lastTs: Long,
    val entries: List<RelayQueuedEntry>,
    val packet: RelayPacketData?,
)

/**
 * Persistent outbox автора. Запись и packet сохраняются атомарно до сети; ACK не подтверждает применение PendingEdit.
 * Приложение однопроцессное: @Synchronized защищает состояние, а BlobStorage выполняет атомарную замену на диске.
 */
class RelayOutbox(
    private val storage: BlobStorage,
    val nodeId: String,
    private val clock: () -> Long = { System.currentTimeMillis() },
) {
    private var state: RelayOutboxStateData

    init {
        if (!PairInfo.validNode(nodeId)) throw CoreException.badData("идентификатор узла outbox")
        state = readState()
    }

    @Synchronized fun count(): Int = state.entries.size
    @Synchronized fun entries(): List<RelayQueuedEntry> = state.entries.toList()
    @Synchronized fun nextQ(): Long = state.nextQ
    @Synchronized fun baseSeq(): Long = state.baseSeq
    @Synchronized fun activePacket(): RelayPacket? = state.packet?.toPacket()

    @Synchronized
    fun enqueueEdit(
        table: String,
        gid: String,
        values: JsonObject,
        delete: Boolean = false,
        caseGid: String? = null,
        key: SyncKey,
    ): RelayQueuedEntry {
        if (table.isBlank() || table.length > 80 || gid.isBlank() || gid.length > 128 ||
            caseGid?.let { it.isBlank() || it.length > 128 } == true
        ) {
            throw CoreException.badData("запись журнала")
        }
        if (state.nextQ <= 0 || state.nextQ == Long.MAX_VALUE) throw CoreException.badData("счётчик очереди relay")
        val q = state.nextQ
        val eid = newUuid()
        val ts = nextTimestamp()
        val entry = buildJsonObject {
            put("t", table)
            put("g", gid)
            put("ts", ts)
            put("n", nodeId)
            put("q", q)
            put("eid", eid)
            if (delete) put("d", 1) else put("v", values)
        }
        return enqueue(entry, q, eid, ts, null, caseGid, key)
    }

    @Synchronized
    fun enqueueCommand(commandId: String, kind: String, args: String, key: SyncKey): RelayQueuedEntry {
        if (!validCommandId(commandId) || kind.isBlank() || kind.length > 80 ||
            state.entries.any { it.commandId == commandId }
        ) throw CoreException.badData("команда relay")
        val eid = newUuid()
        val ts = nextTimestamp()
        val values = buildJsonObject {
            put("kind", kind)
            put("args", args)
            put("status", "new")
            put("origin", "Android")
            put("created_at", moscowDateTime(ts))
        }
        val entry = buildJsonObject {
            put("t", "remote_commands")
            put("g", commandId)
            put("ts", ts)
            put("n", nodeId)
            put("q", 0)
            put("eid", eid)
            put("status", "new")
            put("v", values)
        }
        return enqueue(entry, 0, eid, ts, commandId, null, key)
    }

    private fun enqueue(
        entry: JsonObject,
        q: Long,
        eid: String,
        ts: Long,
        commandId: String?,
        caseGid: String?,
        key: SyncKey,
    ): RelayQueuedEntry {
        val sealed = key.journalLine(PersistentJson.canonical(entry).jsonObject)
        StrictBase64.decode(sealed, if (commandId == null) MAX_JOURNAL_ENTRY_BYTES else MAX_COMMAND_BYTES)
        val queued = RelayQueuedEntry(q, eid, ts, nodeId, sealed, commandId, caseGid)
        val updated = state.copy(
            nextQ = if (commandId == null) q + 1 else state.nextQ,
            lastTs = ts,
            entries = state.entries + queued,
        )
        persist(updated)
        state = updated
        return queued
    }

    /** Повтор после перезапуска возвращает прежние id/body/base_seq, даже если появились новые записи. */
    @Synchronized
    fun packet(): RelayPacket? {
        state.packet?.let { return it.toPacket() }
        val first = state.entries.firstOrNull() ?: return null
        val kind = if (first.commandId == null) RelayPacketKind.JOURNAL else RelayPacketKind.COMMAND
        val body = packetBody(first, kind, state.baseSeq)
        val packet = RelayPacketData(
            id = newUuid(),
            kind = kind,
            entry = first,
            baseSeq = state.baseSeq,
            body = java.util.Base64.getEncoder().encodeToString(body),
        )
        val updated = state.copy(packet = packet)
        persist(updated)
        state = updated
        return packet.toPacket()
    }

    /** При journal_base_mismatch сетевой слой не вызывает этот метод: packet и baseSeq остаются прежними. */
    @Synchronized
    fun acknowledge(packetId: String, nextCursor: Long) {
        val packet = state.packet
        if (packet == null || packet.id != packetId || nextCursor < 0) {
            throw CoreException.badData("подтверждение relay")
        }
        if (packet.kind == RelayPacketKind.JOURNAL && nextCursor < packet.baseSeq) {
            throw CoreException.badData("подтверждение relay")
        }
        val updated = state.copy(
            baseSeq = if (packet.kind == RelayPacketKind.JOURNAL) nextCursor else state.baseSeq,
            entries = state.entries.filterNot { it.eid == packet.entry.eid },
            packet = null,
        )
        persist(updated)
        state = updated
    }

    /** Wi-Fi ACK удаляет только transport packet: relay base_seq меняет исключительно ACK relay. */
    @Synchronized
    fun acknowledgeWifi(packetId: String) {
        val packet = state.packet
        if (packet == null || packet.id != packetId) throw CoreException.badData("подтверждение Wi-Fi")
        val updated = state.copy(
            entries = state.entries.filterNot { it.eid == packet.entry.eid },
            packet = null,
        )
        persist(updated)
        state = updated
    }

    /** Очередь очищается, но технические q/base_seq/timestamp того же автора не переиспользуются. */
    @Synchronized
    fun reset() {
        val updated = RelayOutboxStateData(
            v = VERSION,
            nodeId = nodeId,
            nextQ = state.nextQ,
            baseSeq = state.baseSeq,
            lastTs = state.lastTs,
            entries = emptyList(),
            packet = null,
        )
        persist(updated)
        state = updated
    }

    private fun nextTimestamp(): Long {
        if (state.lastTs == Long.MAX_VALUE) throw CoreException.badData("счётчик времени relay")
        val now = clock()
        if (now <= 0) throw CoreException.badData("время записи relay")
        return maxOf(now, state.lastTs + 1)
    }

    private fun readState(): RelayOutboxStateData {
        try {
            val blob = storage.read() ?: return RelayOutboxStateData(
                VERSION, nodeId, 1, 0, 0, emptyList(), null,
            )
            if (blob.isEmpty() || blob.size > MAX_STATE_BYTES) throw CoreException.badData("размер outbox")
            val decoded = PersistentJson.json.decodeFromString(
                RelayOutboxStateData.serializer(), String(blob, Charsets.UTF_8),
            )
            validate(decoded)
            if (!blob.contentEquals(encode(decoded))) throw CoreException.badData("неканонический outbox")
            return decoded
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("локальная очередь relay повреждена")
        }
    }

    private fun persist(updated: RelayOutboxStateData) {
        try {
            storage.write(encode(updated))
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("сохранение локальной очереди relay")
        }
    }

    private fun encode(value: RelayOutboxStateData): ByteArray {
        validate(value)
        return PersistentJson.bytes(
            PersistentJson.json.encodeToJsonElement(RelayOutboxStateData.serializer(), value),
        ).also { if (it.size > MAX_STATE_BYTES) throw CoreException.badData("размер outbox") }
    }

    private fun validate(value: RelayOutboxStateData) {
        val journals = value.entries.filter { it.commandId == null }
        val commands = value.entries.filter { it.commandId != null }
        val ordered = value.entries.zipWithNext().all { (a, b) -> a.ts < b.ts }
        val validEntries = value.entries.all { entry ->
            validUuid(entry.eid) && entry.n == nodeId && entry.ts > 0 && entry.ts <= value.lastTs &&
                entry.caseGid?.let { it.isNotBlank() && it.length <= 128 } != false &&
                (entry.commandId == null || entry.caseGid == null) &&
                try {
                    StrictBase64.decode(
                        entry.data,
                        if (entry.commandId == null) MAX_JOURNAL_ENTRY_BYTES else MAX_COMMAND_BYTES,
                    )
                    true
                } catch (_: CoreException) {
                    false
                }
        }
        if (value.v != VERSION || value.nodeId != nodeId || value.nextQ <= 0 || value.baseSeq < 0 ||
            value.lastTs < 0 || !ordered || !validEntries ||
            journals.any { it.q <= 0 || it.q >= value.nextQ } ||
            commands.any { it.q != 0L || !validCommandId(it.commandId.orEmpty()) } ||
            journals.map { it.q }.distinct().size != journals.size ||
            journals.map { it.q } != journals.map { it.q }.sorted() ||
            commands.map { it.commandId }.distinct().size != commands.size ||
            value.entries.map { it.eid }.distinct().size != value.entries.size
        ) throw CoreException.badData("локальная очередь relay повреждена")

        value.packet?.let { packet ->
            val expectedKind = if (packet.entry.commandId == null) RelayPacketKind.JOURNAL else RelayPacketKind.COMMAND
            val valid = validUuid(packet.id) && packet.kind == expectedKind && packet.baseSeq == value.baseSeq &&
                packet.entry == value.entries.firstOrNull() &&
                try {
                    val body = StrictBase64.decode(packet.body, MAX_BODY_BYTES)
                    packetBody(packet.entry, packet.kind, packet.baseSeq).contentEquals(body)
                } catch (_: CoreException) {
                    false
                }
            if (!valid) throw CoreException.badData("локальный пакет relay повреждён")
        }
    }

    companion object {
        const val VERSION = 1
        const val MAX_JOURNAL_ENTRY_BYTES = 1024 * 1024
        const val MAX_COMMAND_BYTES = 256 * 1024
        const val MAX_BODY_BYTES = 2 * MAX_JOURNAL_ENTRY_BYTES
        const val MAX_STATE_BYTES = 16 * 1024 * 1024

        fun validCommandId(id: String): Boolean = id.matches(Regex("[A-Za-z0-9_-]{1,80}"))

        private fun validUuid(value: String): Boolean = try {
            UUID.fromString(value).toString() == value
        } catch (_: IllegalArgumentException) {
            false
        }

        private fun newUuid(): String = UUID.randomUUID().toString()

        private fun packetBody(entry: RelayQueuedEntry, kind: RelayPacketKind, baseSeq: Long): ByteArray {
            val body = buildJsonObject {
                put("node_id", entry.n)
                when (kind) {
                    RelayPacketKind.JOURNAL -> {
                        put("base_seq", baseSeq)
                        putJsonArray("entries") {
                            addJsonObject {
                                put("entry_id", entry.eid)
                                put("data", entry.data)
                            }
                        }
                    }
                    RelayPacketKind.COMMAND -> {
                        if (!validCommandId(entry.commandId.orEmpty())) throw CoreException.badData("команда relay")
                        put("command_id", entry.commandId)
                        put("entry", entry.data)
                    }
                }
            }
            return PersistentJson.bytes(body)
        }

        private fun moscowDateTime(timestamp: Long): String = SimpleDateFormat(
            "dd.MM.yyyy HH:mm", Locale("ru", "RU"),
        ).apply {
            timeZone = TimeZone.getTimeZone("Europe/Moscow")
        }.format(Date(timestamp))
    }
}
