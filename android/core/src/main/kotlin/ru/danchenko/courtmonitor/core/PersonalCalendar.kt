package ru.danchenko.courtmonitor.core

import java.nio.ByteBuffer
import java.time.Instant
import java.time.LocalDate
import java.time.OffsetDateTime
import java.time.ZoneId
import java.util.UUID
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** Personal records are NOT imported hearings. No network, polling or OS alarms here.
 * Dates are ISO civil days, timed fields ISO offset timestamps + IANA zone. */
@Serializable
data class PersonalCalendarDraft(
    val kind:String,
    val title:String,
    val notes:String="",
    val day:String?=null,
    val dayEnd:String?=null,
    val start:String?=null,
    val end:String?=null,
    val tzid:String?=null,
    val due:String?=null,
    val caseRef:String?=null,
    val status:String="open",
    val category:String="",
    val location:String="",
    val reminders:List<Int> = emptyList(),
) {
    override fun toString()="PersonalCalendarDraft(redacted)"
    internal fun validated():PersonalCalendarDraft {
        require(kind in setOf("meeting","task","note"))
        require(status in setOf("open","completed","cancelled") && (status!="completed" || kind=="task"))
        require(text(title,500) && title.isNotBlank() && text(notes,50000) &&
            text(category,100) && text(location,1000))
        require(caseRef==null || (text(caseRef,256) && caseRef.isNotBlank()))
        if(due!=null){ require(kind=="task"); civil(due) }
        when {
            day!=null -> {
                val first=civil(day)
                require(dayEnd==null || civil(dayEnd)>=first)
                require(start==null && end==null && tzid==null)
            }
            start!=null -> {
                require(dayEnd==null && end!=null && tzid!=null)
                val zone=iana(tzid)
                val a=timed(start,zone); val b=timed(end,zone)
                require(b.toInstant()>a.toInstant())
            }
            else -> require(dayEnd==null && end==null && tzid==null && kind!="meeting")
        }
        require(reminders.size<=8 && reminders.all{it in 0..43200})
        require(reminders.isEmpty() || day!=null || start!=null || due!=null)
        return copy(reminders=reminders.distinct().sorted())
    }

    /** End of a timed event is exclusive (a midnight finish doesn't occupy next day). */
    internal fun bounds(zone:ZoneId):Pair<LocalDate,LocalDate>? = when {
        day!=null -> civil(day) to civil(dayEnd?:day)
        start!=null -> OffsetDateTime.parse(start).toInstant().atZone(zone).toLocalDate() to
            OffsetDateTime.parse(requireNotNull(end)).toInstant().minusNanos(1).atZone(zone).toLocalDate()
        due!=null -> civil(due) to civil(due)
        else -> null
    }

    companion object {
        internal fun text(value:String,max:Int)=Character.codePointCount(value,0,value.length)<=max &&
            value.none{it.code<32 && it!='\n' && it!='\t' || it.code==127}
        internal fun civil(value:String):LocalDate {
            require(Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}").matches(value))
            return LocalDate.parse(value).also{require(it.year in 1..9999)}
        }
        internal fun iana(value:String):ZoneId {
            require(value.length<=128 && value in ZoneId.getAvailableZoneIds())
            return ZoneId.of(value)
        }
        private fun timed(value:String, zone:ZoneId):OffsetDateTime {
            require(value.length<=40)
            return OffsetDateTime.parse(value).also {
                require(it.year in 1..9999 && it.offset in zone.rules.getValidOffsets(it.toLocalDateTime()))
            }
        }
    }
}

@Serializable
data class PersonalCalendarRecord(
    val id:String,val version:Long,val updatedAt:Long,val draft:PersonalCalendarDraft?=null,
) {
    /** Null body is a content-erasing tombstone, reserved for later conflict-safe sync. */
    val deleted:Boolean get()=draft==null
    override fun toString()="PersonalCalendarRecord(redacted)"
}
data class PersonalCalendarItem(val id:String,val record:PersonalCalendarRecord,val first:LocalDate?,val last:LocalDate?,
    val start:Instant?=null,val end:Instant?=null)
data class PersonalCalendarView(val scheduled:List<PersonalCalendarItem>,val overdue:List<PersonalCalendarItem>,val undated:List<PersonalCalendarItem>)
class PersonalCalendarConflict:IllegalStateException("Запись изменилась или удалена. Обновите календарь.")
class PersonalCalendarStoreException:Exception("Не удалось прочитать или сохранить локальный календарь.")

@Serializable
data class PersonalCalendarState(val records:List<PersonalCalendarRecord> = emptyList()) {
    override fun toString()="PersonalCalendarState(redacted)"
    internal fun validated():PersonalCalendarState {
        require(records.map{it.id}.toSet().size==records.size)
        for(record in records){
            require(UUID.fromString(record.id).toString()==record.id)
            require(record.version>=1 && record.updatedAt in 1..MAX_EPOCH)
            record.draft?.validated()
        }
        return this
    }

    fun project(first:LocalDate,last:LocalDate,today:LocalDate,viewZone:String="Europe/Moscow"):PersonalCalendarView {
        require(!last.isBefore(first) && !last.isAfter(first.plusDays(365)))
        val zone=PersonalCalendarDraft.iana(viewZone)
        val scheduled=mutableListOf<PersonalCalendarItem>(); val overdue=mutableListOf<PersonalCalendarItem>()
        val undated=mutableListOf<PersonalCalendarItem>()
        for(record in records){
            val draft=record.draft?:continue
            val bounds=draft.bounds(zone)
            val item=PersonalCalendarItem("personal:"+record.id,record,bounds?.first,bounds?.second,
                draft.start?.let{OffsetDateTime.parse(it).toInstant()},draft.end?.let{OffsetDateTime.parse(it).toInstant()})
            val due=draft.due?.let{PersonalCalendarDraft.civil(it)}
            if(draft.kind=="task" && draft.status=="open" && due!=null && due<today)overdue.add(item)
            if(bounds==null)undated.add(item)
            else if(bounds.first<=last && bounds.second>=first)scheduled.add(item)
            if(due!=null && due in first..last && (bounds==null || due !in bounds.first..bounds.second))
                scheduled.add(item.copy(id=item.id+":due",first=due,last=due,start=null,end=null))
        }
        return PersonalCalendarView(scheduled.sortedWith(compareBy({it.first},{it.start!=null},{it.start},
            {it.record.draft?.title?.lowercase()},{it.id})),
            overdue.sortedWith(compareBy({it.record.draft?.due},{it.id})),
            undated.sortedWith(compareBy({it.record.draft?.title?.lowercase()},{it.id})))
    }
    companion object { internal const val MAX_EPOCH=4_102_444_800L }
}

/** App-local, single encrypted AtomicFile, serialized CAS mutations. No implicit
 * save on read; a failed write preserves the previous committed state. No arbitrary
 * record count limit, only the bounded encrypted byte budget. */
class EncryptedPersonalCalendarStore(
    private val storage:PersonalReaderStorage,
    private val cipher:PairingCipher,
    private val now:()->Long={Instant.now().epochSecond},
) {
    private val json=Json{ignoreUnknownKeys=false;isLenient=false}
    fun load():PersonalCalendarState=synchronized(lock){read()}
    fun create(draft:PersonalCalendarDraft):PersonalCalendarRecord=synchronized(lock){
        val state=read()
        val record=PersonalCalendarRecord(UUID.randomUUID().toString(),1,stamp(),draft.validated())
        write(PersonalCalendarState(state.records+record))
        record
    }
    fun update(id:String,expectedVersion:Long,draft:PersonalCalendarDraft):PersonalCalendarRecord=
        synchronized(lock){mutate(id,expectedVersion,draft.validated())}
    fun delete(id:String,expectedVersion:Long):Unit=synchronized(lock){mutate(id,expectedVersion,null);Unit}
    fun erase():Unit=synchronized(lock){try{storage.delete()}catch(_:Exception){throw PersonalCalendarStoreException()}}
    private fun stamp()=now().also{require(it in 1..PersonalCalendarState.MAX_EPOCH)}
    private fun mutate(id:String,version:Long,draft:PersonalCalendarDraft?):PersonalCalendarRecord {
        require(version>=1 && version<Long.MAX_VALUE)
        val state=read()
        val current=state.records.firstOrNull{it.id==id && !it.deleted && it.version==version}
            ?:throw PersonalCalendarConflict()
        val record=current.copy(version=version+1,updatedAt=maxOf(current.updatedAt,stamp()),draft=draft)
        write(PersonalCalendarState(state.records.map{if(it.id==id)record else it}))
        return record
    }
    private fun read():PersonalCalendarState {
        try {
            val blob=storage.read()?:return PersonalCalendarState()
            require(blob.size in 28..MAX_ENCRYPTED_BYTES)
            val plain=cipher.open(blob)
            require(plain.size<=MAX_BYTES)
            val text=Charsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(plain)).toString()
            return json.decodeFromString(PersonalCalendarState.serializer(),text).validated()
        }catch(_:Exception){throw PersonalCalendarStoreException()}
    }
    private fun write(state:PersonalCalendarState){
        try {
            val plain=json.encodeToString(PersonalCalendarState.serializer(),state.validated()).toByteArray(Charsets.UTF_8)
            require(plain.size<=MAX_BYTES)
            val blob=cipher.seal(plain)
            require(blob.size in 28..MAX_ENCRYPTED_BYTES)
            storage.write(blob)
        }catch(_:Exception){throw PersonalCalendarStoreException()}
    }
    companion object {
        private val lock=Any()
        const val MAX_BYTES=16*1024*1024
        const val MAX_ENCRYPTED_BYTES=MAX_BYTES+28
    }
}
