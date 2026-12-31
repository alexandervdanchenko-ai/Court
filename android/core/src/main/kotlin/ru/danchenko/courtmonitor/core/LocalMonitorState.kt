package ru.danchenko.courtmonitor.core

import java.nio.ByteBuffer
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** Explicit opt-in local monitor data. No pairing secret, document or court credentials. */
@Serializable
data class LocalMonitorEntry(
    val case:PersonalReaderCase,
    val pcGenerated:Long,
    val observation:PublicCourtObservation?=null,
    val lastAttempt:Long=0,
    val lastError:String?=null,
    val identityConflict:Boolean=false,
    val lastChanged:Boolean=false,
) {
    override fun toString()="LocalMonitorEntry(redacted)"
    // A PC snapshot's generated time is publication time, not evidence that
    // this case was checked. Never silently replace a verified local hearing.
    fun effectiveCase():PersonalReaderCase =
        observation?.let{case.copy(nextHearing=it.nextHearing.orEmpty())} ?: case
}

@Serializable
data class LocalMonitorState(
    val binding:String,
    val enabled:Boolean=false,
    val intervalMinutes:Int=30,
    val entries:List<LocalMonitorEntry> = emptyList(),
) {
    override fun toString()="LocalMonitorState(redacted)"
    init {
        require(PublicMonitorLink.validRef(binding))
        require(intervalMinutes in 15..1440)
        require(!enabled || entries.isNotEmpty())
    }

    /** Only explicit user selection may add targets or clear an identity conflict. */
    fun select(cases:List<PersonalReaderCase>, snapshotGenerated:Long,
               enabled:Boolean, intervalMinutes:Int):LocalMonitorState {
        require(snapshotGenerated in 0..MAX_EPOCH)
        require(cases.all(PublicMonitorLink::eligible))
        require(cases.map{it.caseRef}.toSet().size==cases.size)
        val old=entries.associateBy{it.case.caseRef}
        val selected=cases.map{source->
            // Autonomous checks need identity and hearing only, never the synced party list.
            val case=source.copy(details=null)
            val previous=old[case.caseRef]?.takeIf{same(it.case,case)}
            if(previous!=null && !previous.identityConflict) {
                if(case!=previous.case && snapshotGenerated>=previous.pcGenerated)previous.copy(case=case,pcGenerated=snapshotGenerated)
                else previous
            } else {
                require(snapshotGenerated>0)
                LocalMonitorEntry(case,snapshotGenerated)
            }
        }
        return LocalMonitorState(binding,enabled,intervalMinutes,selected).validated()
    }

    /** Update exact selected metadata; no automatic enable/add or stale hearing overwrite. */
    fun merge(snapshot:PersonalReaderSnapshot):LocalMonitorState {
        require(snapshot.generated in 1..MAX_EPOCH)
        val targets=snapshot.cases.filter(PublicMonitorLink::eligible)
        require(targets.map{it.caseRef}.toSet().size==targets.size)
        val byRef=targets.associateBy{it.caseRef}
        return copy(entries=entries.map{entry->
            val next=byRef[entry.case.caseRef]
            when {
                next==null || snapshot.generated<entry.pcGenerated -> entry
                !same(entry.case,next) -> entry.copy(identityConflict=true)
                entry.identityConflict -> entry
                else -> entry.copy(case=next.copy(details=null),pcGenerated=snapshot.generated)
            }
        }).validated()
    }

    /** Only the adapter's verified complete observation may replace prior evidence. */
    fun observed(observation:PublicCourtObservation, changed:Boolean=false):LocalMonitorState {
        require(observation.checkedAt in 1..MAX_EPOCH)
        require(entries.any{it.case.caseRef==observation.caseRef})
        return copy(entries=entries.map{entry->
            if(entry.case.caseRef!=observation.caseRef || entry.identityConflict ||
                observation.checkedAt<entry.lastAttempt) entry
            else{
                require(matches(entry.case,observation))
                entry.copy(observation=observation,lastAttempt=observation.checkedAt,lastError=null,lastChanged=changed)
            }
        }).validated()
    }

    /** Failed/captcha/partial checks update only the attempt, never last-known evidence. */
    fun failed(caseRef:String,error:String,checkedAt:Long):LocalMonitorState {
        require(checkedAt in 1..MAX_EPOCH && safe(error,256))
        return copy(entries=entries.map{entry->
            if(entry.case.caseRef==caseRef && checkedAt>=entry.lastAttempt)
                entry.copy(lastAttempt=checkedAt,lastError=error)
            else entry
        }).validated()
    }

    internal fun validated():LocalMonitorState {
        require(entries.map{it.case.caseRef}.toSet().size==entries.size)
        for(entry in entries){
            require(PublicMonitorLink.eligible(entry.case) && entry.pcGenerated in 1..MAX_EPOCH)
            require(listOf(entry.case.number,entry.case.courtName,entry.case.instance,entry.case.nextHearing)
                .all{safe(it,512)})
            require(entry.lastAttempt in 0..MAX_EPOCH && (entry.lastError==null || safe(entry.lastError,256)))
            entry.observation?.let{obs->
                require(matches(entry.case,obs) && obs.checkedAt in 1..entry.lastAttempt)
                require(safe(obs.status,256) && safe(obs.result,256) &&
                    (obs.nextHearing==null || safe(obs.nextHearing,64)))
                obs.mgsParties?.let{parties->
                    require(PublicCourtMonitor.canonicalUrl(obs.publicUrl)!=null && parties.checkedAt<=obs.checkedAt)
                    parties.validated()
                }
                require(obs.events.size<=128)
                for(event in obs.events){
                    require(safe(event.date,10) && (event.time==null || safe(event.time,5)) &&
                        safe(event.name,256) && safe(event.result,256) && safe(event.place,128))
                    event.hearingType?.let{type->
                        require(PublicCourtMonitor.canonicalUrl(obs.publicUrl)!=null &&
                            type in setOf("hearing","preliminary","conversation","interview","preparation","unknown"))
                    }
                }
            }
        }
        return this
    }

    companion object {
        private const val MAX_EPOCH=4_102_444_800L
        private fun safe(s:String,limit:Int)=Character.codePointCount(s,0,s.length)<=limit &&
            s.none{it.code<32 && it!='\n' && it!='\t' || it.code==127}
        private fun same(a:PersonalReaderCase,b:PersonalReaderCase)=
            a.caseRef==b.caseRef && a.publicUrl==b.publicUrl && a.uid==b.uid
        private fun matches(c:PersonalReaderCase,obs:PublicCourtObservation)=
            c.caseRef==obs.caseRef && c.publicUrl==obs.publicUrl && c.uid==obs.uid
    }
}

class LocalMonitorException:Exception("Не удалось прочитать или сохранить локальный мониторинг.")

/** Separate encrypted, atomically written metadata. No arbitrary case count limit;
 * a bounded byte budget protects memory just as it does the PC snapshot protocol.
 */
class EncryptedLocalMonitorStore(private val storage:PersonalReaderStorage,private val cipher:PairingCipher) {
    private val json=Json{ignoreUnknownKeys=false;isLenient=false}
    @Synchronized fun loadCurrent():LocalMonitorState? {
        return try {
            val blob=storage.read() ?: return null
            require(blob.size in 28..MAX_ENCRYPTED_BYTES)
            val data=cipher.open(blob)
            require(data.size<=MAX_BYTES)
            val text=Charsets.UTF_8.newDecoder().decode(ByteBuffer.wrap(data)).toString()
            json.decodeFromString(LocalMonitorState.serializer(),text).validated()
        }catch(_:Exception){throw LocalMonitorException()}
    }

    /** Call only with confirmed current pairing. New binding never inherits old choices. */
    @Synchronized fun load(binding:String):LocalMonitorState {
        val current=loadCurrent()
        if(current!=null && current.binding==binding)return current
        if(current!=null)disconnect()
        return LocalMonitorState(binding)
    }
    @Synchronized fun save(state:LocalMonitorState) {
        try{
            val data=json.encodeToString(LocalMonitorState.serializer(),state.validated()).toByteArray(Charsets.UTF_8)
            require(data.size<=MAX_BYTES)
            val blob=cipher.seal(data)
            require(blob.size in 28..MAX_ENCRYPTED_BYTES)
            storage.write(blob)
        }catch(_:Exception){throw LocalMonitorException()}
    }
    @Synchronized fun disconnect(){
        try{storage.delete()}catch(_:Exception){throw LocalMonitorException()}
    }
    companion object {
        const val MAX_BYTES=16*1024*1024
        const val MAX_ENCRYPTED_BYTES=MAX_BYTES+28
    }
}
