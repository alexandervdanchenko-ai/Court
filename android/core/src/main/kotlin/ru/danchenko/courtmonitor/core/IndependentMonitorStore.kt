package ru.danchenko.courtmonitor.core

import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.UUID
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** Independent telephone registry only, never paired PC state. One encrypted
 * record atomically commits scheduling and last-known public findings. */
@Serializable
data class IndependentMonitorRecord(
    val registryId:String,val schedule:IndependentMonitorSchedule,val cache:LocalMonitorState
) {
    override fun toString()="IndependentMonitorRecord(redacted)"
    internal fun validated():IndependentMonitorRecord {
        require(UUID.fromString(registryId).toString()==registryId)
        require(IndependentMonitorPolicy.validated(schedule)==schedule)
        require(cache.binding==binding(registryId) && !cache.enabled && cache.intervalMinutes==schedule.intervalMinutes)
        cache.validated()
        require(cache.entries.map{it.case.caseRef}.toSet()==schedule.entries.keys)
        require(cache.entries.all{e->e.case.details==null && IndependentMonitorPolicy.matches(schedule,e.case)})
        return this
    }

    /** Explicit configuration, not automatic inheritance from a PC or a new registry. */
    fun configure(cases:List<PersonalReaderCase>,enable:Boolean,confirmed:Boolean,interval:Int,now:Long):IndependentMonitorRecord {
        val next=IndependentMonitorPolicy.configure(schedule,cases,enable,confirmed,now,interval)
        if(!enable)return copy(schedule=next,cache=cache.copy(intervalMinutes=interval)).validated()
        // Never preserve an observation when even a non-URL identity field changed.
        val unchanged=cache.entries.filter{old->
            val ref=old.case.caseRef
            val previous=schedule.entries[ref]
            val current=next.entries[ref]
            previous!=null && current!=null && previous.identity==current.identity
        }
        val clean=cache.copy(entries=unchanged)
        val manual=unchanged.filter{next.entries[it.case.caseRef]?.manualOnly==true}.map{it.case}
        val selected=clean.select(cases+manual,now,false,interval)
        return copy(schedule=next,cache=selected).validated()
    }

    fun claim(cases:List<PersonalReaderCase>,budget:IndependentMonitorBudget,now:Long):Pair<IndependentMonitorRecord,IndependentMonitorStep>{
        val step=IndependentMonitorPolicy.claimNext(schedule,cases,budget,now)
        // The policy may recover an abandoned lease before claiming a following
        // row. Record the same failure atomically in the observation cache;
        // otherwise the old verified result would still appear latest/current.
        val expired=schedule.active?.takeIf{now>=it.expiresAt && step.schedule.active!=it}
        val updated=expired?.let{cache.failed(it.ref,PublicCourtStatus.UNAVAILABLE.name,now)} ?:cache
        return copy(schedule=step.schedule,cache=updated).validated() to step
    }
    /** Explicit single-case admission, sharing the persisted lease and cache. */
    fun claimManual(case:PersonalReaderCase,confirmed:Boolean,now:Long):Pair<IndependentMonitorRecord,IndependentMonitorStep>{
        val step=IndependentMonitorPolicy.claimManual(schedule,case,confirmed,now)
        val expired=schedule.active?.takeIf{now>=it.expiresAt && step.schedule.active!=it}
        var updated=expired?.let{cache.failed(it.ref,PublicCourtStatus.UNAVAILABLE.name,now)} ?:cache
        if(step.decision is IndependentMonitorDecision.Check && !IndependentMonitorPolicy.matches(schedule,case)){
            val kept=updated.entries.filter{it.case.caseRef!=case.caseRef}
            updated=updated.copy(entries=kept).select(kept.map{it.case}+case,now,false,schedule.intervalMinutes)
        }
        return copy(schedule=step.schedule,cache=updated).validated() to step
    }
    fun complete(claim:IndependentMonitorClaim,case:PersonalReaderCase,result:PublicCourtResult,now:Long):IndependentMonitorRecord {
        require(IndependentMonitorPolicy.matches(schedule,case) && case.caseRef==claim.ref)
        val next=IndependentMonitorPolicy.finish(schedule,claim,result.status,now)
        val updated=when(result.status){
            PublicCourtStatus.VERIFIED,PublicCourtStatus.UNCHANGED->{
                val obs=requireNotNull(result.observation)
                require(obs.caseRef==claim.ref && obs.publicUrl==case.publicUrl && obs.uid==case.uid &&
                    obs.checkedAt>=claim.startedAt && obs.checkedAt<=now)
                cache.observed(obs,result.changed)
            }
            else->cache.failed(claim.ref,result.status.name,now)
        }
        return copy(schedule=next,cache=updated).validated()
    }
    fun previous(case:PersonalReaderCase):PublicCourtObservation? =
        if(IndependentMonitorPolicy.matches(schedule,case))cache.entries.firstOrNull{it.case.caseRef==case.caseRef}?.observation else null

    /** UI reads only an exact current candidate, never removed/edited identities. */
    fun finding(case:PersonalReaderCase):LocalMonitorEntry? =
        if(IndependentMonitorPolicy.matches(schedule,case))cache.entries.firstOrNull{it.case.caseRef==case.caseRef} else null
    companion object {
        private fun binding(id:String)=MessageDigest.getInstance("SHA-256")
            .digest(("courtmon-independent-monitor/1|"+id).toByteArray(Charsets.UTF_8))
            .joinToString(""){"%02x".format(it.toInt() and 255)}
        fun create(registryId:String)=IndependentMonitorRecord(registryId,IndependentMonitorSchedule(),
            LocalMonitorState(binding(registryId))).validated()
    }
}
class IndependentMonitorStoreException:Exception("Не удалось прочитать или сохранить фоновый мониторинг.")
class EncryptedIndependentMonitorStore(private val storage:PersonalReaderStorage,private val cipher:PairingCipher) {
    private val json=Json{ignoreUnknownKeys=false;isLenient=false}
    @Synchronized fun load():IndependentMonitorRecord? {
        return try{
        val blob=storage.read() ?: return null
        require(blob.size in 28..MAX_ENCRYPTED_BYTES)
        val plain=cipher.open(blob);require(plain.size<=MAX_BYTES)
        val text=Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(plain)).toString()
        json.decodeFromString(IndependentMonitorRecord.serializer(),text).validated()
        }catch(_:Exception){throw IndependentMonitorStoreException()}
    }
    @Synchronized fun save(value:IndependentMonitorRecord){
        try{
            val plain=json.encodeToString(IndependentMonitorRecord.serializer(),value.validated()).toByteArray(Charsets.UTF_8)
            require(plain.size<=MAX_BYTES)
            val blob=cipher.seal(plain);require(blob.size in 28..MAX_ENCRYPTED_BYTES)
            storage.write(blob)
        }catch(_:Exception){throw IndependentMonitorStoreException()}
    }
    companion object {
        const val MAX_BYTES=16*1024*1024
        const val MAX_ENCRYPTED_BYTES=MAX_BYTES+28
    }
}
