package ru.danchenko.courtmonitor.core

import java.net.URI
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.security.MessageDigest
import java.util.UUID
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

/** Personal Android local registry. These records are never desktop write commands. */
private const val REGISTRY_MAX_EPOCH=4_102_444_800L
private val registryIdPattern=Regex("[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
private fun validId(value:String)=registryIdPattern.matches(value)
private fun registryTime(value:Long)=value in 1..REGISTRY_MAX_EPOCH
// Compare only known aliases; do not normalize arbitrary query parameters or
// infer a tribunal/case from a number. The actual validated URL remains stored.
internal fun publicIdentity(raw:String?):String? {
    val safe=PublicMonitorLink.safeUrl(raw) ?: return null
    val uri=URI(safe)
    val host=when(uri.host){"mos-gorsud.ru"->"www.mos-gorsud.ru";"www.vsrf.ru"->"vsrf.ru";else->uri.host}
    val path=uri.rawPath
    val leaf=path.substringAfterLast('/')
    val normalizedPath=if(leaf.matches(Regex("[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")))
        path.substringBeforeLast('/')+"/"+leaf.lowercase(java.util.Locale.ROOT) else path
    return "https://$host$normalizedPath"+(uri.rawQuery?.let{"?$it"} ?: "")
}
private fun safeText(value:String,maximum:Int,multiline:Boolean=false):Boolean=
    Character.codePointCount(value,0,value.length)<=maximum &&
        value.none{ c ->
            (c.code<32 && !(multiline && (c=='\n' || c=='\t'))) ||
                c.code==127 || c.code in 0x202a..0x202e || c.code in 0x2066..0x2069
        }

@Serializable
data class LocalCaseFields(
    val number:String="",
    val court:String="",
    val instance:String="",
    val publicUrl:String?=null,
    val uid:String?=null,
) {
    override fun toString()="LocalCaseFields(redacted)"
    internal fun validated():LocalCaseFields {
        require(safeText(number,128) && safeText(court,256) && safeText(instance,64))
        require(number==number.trim() && court==court.trim() && instance==instance.trim())
        require(publicUrl==null || PublicMonitorLink.safeUrl(publicUrl)==publicUrl)
        require(PublicMonitorLink.validUid(uid))
        require(number.isNotBlank() || publicUrl!=null)
        return this
    }
    companion object {
        internal fun imported(case:PersonalReaderCase)=LocalCaseFields(case.number.trim(),
            case.courtName.trim(),case.instance.trim(),case.publicUrl,case.uid).validated()
    }
}

/** Opaque lineage and source identity, not a PC credential or an authorization.
 * Snapshot time is publication time, not evidence of a court check.
 */
@Serializable
data class LocalCasePcLink(
    val binding:String,
    val caseRef:String,
    val generated:Long,
    val hearing:String="",
    val identityConflict:Boolean=false,
    val conflictGenerated:Long?=null,
    val publicDetails:PersonalCaseDetails?=null,
    val publicDetailsGenerated:Long?=null,
) {
    override fun toString()="LocalCasePcLink(redacted)"
    internal fun validated():LocalCasePcLink {
        require(PublicMonitorLink.validRef(binding) && PublicMonitorLink.validRef(caseRef))
        require(registryTime(generated) && safeText(hearing,512))
        require(if(publicDetails!=null) publicDetailsGenerated!=null && registryTime(publicDetailsGenerated) && publicDetailsGenerated<=generated else publicDetailsGenerated==null)
        publicDetails?.validated()
        require(if(identityConflict) conflictGenerated!=null && registryTime(conflictGenerated) && conflictGenerated>=generated else conflictGenerated==null)
        return this
    }
    internal fun tombstone()=copy(hearing="",identityConflict=false,conflictGenerated=null,publicDetails=null,publicDetailsGenerated=null)
}

@Serializable
enum class LocalCaseStage { ACTIVE, ARCHIVED, DELETED }

@Serializable
data class LocalCaseRecord(
    val id:String,
    val fields:LocalCaseFields?,
    val title:String="",
    val notes:String="",
    val pc:LocalCasePcLink?=null,
    val stage:LocalCaseStage=LocalCaseStage.ACTIVE,
    val revision:Long=1,
    val createdAt:Long,
    val updatedAt:Long,
    val publicIdentityCheckedAt:Long?=null,
) {
    override fun toString()="LocalCaseRecord(redacted)"
    internal fun validated():LocalCaseRecord {
        require(validId(id) && revision>0 && registryTime(createdAt) && registryTime(updatedAt) && updatedAt>=createdAt)
        pc?.validated()
        if(stage==LocalCaseStage.DELETED) {
            require(fields==null && title.isEmpty() && notes.isEmpty() && publicIdentityCheckedAt==null)
            require(pc==null || (pc.hearing.isEmpty() && !pc.identityConflict && pc.publicDetails==null))
        }else {
            val value=requireNotNull(fields).validated()
            require(safeText(title,160) && safeText(notes,8192,true))
            require(pc==null || value.publicUrl!=null)
            if(publicIdentityCheckedAt!=null)require(pc==null && registryTime(publicIdentityCheckedAt) &&
                publicIdentityCheckedAt<=updatedAt && value.number.isNotBlank() && value.court.isNotBlank() &&
                value.instance.isNotBlank() && PublicCourtMonitor.isDiscoverable(value.publicUrl))
        }
        return this
    }
}

@Serializable
data class LocalCaseRegistry(
    val registryId:String,
    val generation:Long=0,
    val entries:List<LocalCaseRecord> = emptyList(),
    val schema:Int=1,
) {
    override fun toString()="LocalCaseRegistry(redacted)"

    internal fun validated():LocalCaseRegistry {
        require(schema==1 && validId(registryId) && generation>=0)
        val ids=mutableSetOf<String>()
        val links=mutableSetOf<Pair<String,String>>()
        val urls=mutableSetOf<String>()
        for(record in entries) {
            record.validated()
            require(ids.add(record.id))
            record.pc?.let{require(links.add(it.binding to it.caseRef))}
            publicIdentity(record.fields?.publicUrl)?.let{require(urls.add(it))}
        }
        return this
    }

    /** Active and archived are separate views. Tombstones have no user content. */
    fun active():List<LocalCaseRecord> = entries.filter{it.stage==LocalCaseStage.ACTIVE}
    fun archived():List<LocalCaseRecord> = entries.filter{it.stage==LocalCaseStage.ARCHIVED}
    fun find(id:String):LocalCaseRecord?=entries.firstOrNull{it.id==id && it.stage!=LocalCaseStage.DELETED}

    private fun next(records:List<LocalCaseRecord>):LocalCaseRegistry =
        if(records==entries)this else copy(generation=Math.addExact(generation,1),entries=records).validated()

    private fun record(id:String,expectedRevision:Long):LocalCaseRecord {
        val current=entries.firstOrNull{it.id==id} ?: throw IllegalArgumentException("Локальная запись не найдена.")
        require(current.revision==expectedRevision && current.stage!=LocalCaseStage.DELETED)
        return current
    }

    private fun replace(old:LocalCaseRecord,updated:LocalCaseRecord,now:Long):LocalCaseRegistry {
        require(registryTime(now))
        val value=updated.copy(revision=Math.addExact(old.revision,1),updatedAt=maxOf(now,old.updatedAt))
        return next(entries.map{if(it.id==old.id)value else it})
    }

    private fun checkUrl(fields:LocalCaseFields,exceptId:String?=null) {
        publicIdentity(fields.publicUrl)?.let{url->
            require(entries.none{it.id!=exceptId && publicIdentity(it.fields?.publicUrl)==url}) {
                "Эта публичная карточка уже есть в локальном реестре."
            }
        }
    }

    fun addManual(fields:LocalCaseFields,title:String="",notes:String="",now:Long):LocalCaseRegistry {
        fields.validated();require(registryTime(now))
        checkUrl(fields)
        return next(entries+LocalCaseRecord(UUID.randomUUID().toString(),fields,title,notes,
            createdAt=now,updatedAt=now))
    }

    /** Local labels are not imported metadata and never go to the PC. */
    fun editLocal(id:String,expectedRevision:Long,title:String,notes:String,now:Long):LocalCaseRegistry {
        val old=record(id,expectedRevision)
        require(safeText(title,160) && safeText(notes,8192,true))
        if(old.title==title && old.notes==notes)return this
        return replace(old,old.copy(title=title,notes=notes),now)
    }

    /** Explicit manual identity editing (e.g. fill the number after adding a URL).
     * An imported identity can only be resolved using the review path below.
     */
    fun editManualFields(id:String,expectedRevision:Long,fields:LocalCaseFields,
                         confirmed:Boolean,now:Long):LocalCaseRegistry {
        require(confirmed)
        val old=record(id,expectedRevision)
        require(old.pc==null)
        fields.validated();checkUrl(fields,id)
        if(old.fields==fields)return this
        return replace(old,old.copy(fields=fields,publicIdentityCheckedAt=null),now)
    }


    /** Candidate is a preview from one exact public card. Fill missing fields
     * only after explicit confirmation; no silent identity replacement or PC write. */
    fun confirmDiscoveredIdentity(id:String,expectedRevision:Long,candidate:PublicCaseIdentity,
                                  confirmed:Boolean,now:Long):LocalCaseRegistry {
        require(confirmed && registryTime(now) && candidate.checkedAt in (now-600).coerceAtLeast(1)..now)
        val old=record(id,expectedRevision)
        require(old.pc==null && old.stage==LocalCaseStage.ACTIVE)
        val before=requireNotNull(old.fields)
        val fields=LocalCaseFields(candidate.number,candidate.court,candidate.instance,candidate.canonicalUrl,candidate.uid).validated()
        require(publicIdentity(before.publicUrl)!=null && publicIdentity(before.publicUrl)==publicIdentity(fields.publicUrl) &&
            PublicCourtMonitor.isDiscoverable(fields.publicUrl))
        require((before.number.isBlank() || before.number==fields.number) &&
            (before.court.isBlank() || before.court==fields.court) &&
            (before.instance.isBlank() || before.instance==fields.instance) &&
            (before.uid==null || before.uid==fields.uid))
        checkUrl(fields,id)
        if(old.fields==fields && old.publicIdentityCheckedAt==candidate.checkedAt)return this
        return replace(old,old.copy(fields=fields,publicIdentityCheckedAt=candidate.checkedAt),now)
    }

    fun archive(id:String,expectedRevision:Long,confirmed:Boolean,now:Long):LocalCaseRegistry {
        require(confirmed)
        val old=record(id,expectedRevision);require(old.stage==LocalCaseStage.ACTIVE)
        return replace(old,old.copy(stage=LocalCaseStage.ARCHIVED),now)
    }

    fun restoreArchived(id:String,expectedRevision:Long,confirmed:Boolean,now:Long):LocalCaseRegistry {
        require(confirmed)
        val old=record(id,expectedRevision);require(old.stage==LocalCaseStage.ARCHIVED)
        return replace(old,old.copy(stage=LocalCaseStage.ACTIVE),now)
    }

    /** Delete local content, retaining the minimum local ID/source-ref tombstone.
     * A later PC snapshot cannot silently recreate a user-deleted case.
     */
    fun delete(id:String,expectedRevision:Long,confirmed:Boolean,now:Long):LocalCaseRegistry {
        require(confirmed)
        val old=record(id,expectedRevision)
        return replace(old,old.copy(fields=null,title="",notes="",pc=old.pc?.tombstone(),
            stage=LocalCaseStage.DELETED,publicIdentityCheckedAt=null),now)
    }

    private fun importedMap(binding:String,snapshot:PersonalReaderSnapshot):Map<String,PersonalReaderCase> {
        require(PublicMonitorLink.validRef(binding) && registryTime(snapshot.generated))
        val linked=snapshot.cases.filter{it.caseRef!=null}
        require(linked.all(PublicMonitorLink::eligible))
        require(linked.map{it.caseRef}.toSet().size==linked.size)
        return linked.associateBy{requireNotNull(it.caseRef)}
    }

    private fun link(binding:String,snapshot:PersonalReaderSnapshot,case:PersonalReaderCase)=
        LocalCasePcLink(binding,requireNotNull(case.caseRef),snapshot.generated,case.nextHearing,
            publicDetails=case.details,publicDetailsGenerated=if(case.details!=null)snapshot.generated else null).validated()

    /**
     * Caller must provide an authenticated/current, explicitly selected PC snapshot.
     * No anonymous four-field row is auto-identified by number, title or court.
     * A duplicate public URL requires explicit linkage, not silent replacement.
     */
    fun importSelected(binding:String,snapshot:PersonalReaderSnapshot,refs:Set<String>,
                       confirmed:Boolean,now:Long):LocalCaseRegistry {
        require(confirmed && registryTime(now) && refs.isNotEmpty())
        val byRef=importedMap(binding,snapshot)
        require(refs.all{it in byRef})
        val result=entries.toMutableList()
        val existing=entries.mapNotNull{it.pc?.let{link->link.binding to link.caseRef}}.toSet()
        val urls=entries.mapNotNull{publicIdentity(it.fields?.publicUrl)}.toMutableSet()
        for(ref in refs.sorted()) {
            require((binding to ref) !in existing) {"Запись уже связана или удалена ранее."}
            val case=byRef.getValue(ref)
            val fields=LocalCaseFields.imported(case)
            require(urls.add(requireNotNull(publicIdentity(fields.publicUrl)))) {"Публичная карточка уже присутствует; требуется явная сверка."}
            result.add(LocalCaseRecord(UUID.randomUUID().toString(),fields,
                pc=link(binding,snapshot,case),createdAt=now,updatedAt=now))
        }
        return next(result)
    }

    /** Never link by number alone. An existing manual entry must match all
     * known identity fields and the exact allowlisted public URL.
     */
    fun linkManual(id:String,expectedRevision:Long,binding:String,snapshot:PersonalReaderSnapshot,
                   caseRef:String,confirmed:Boolean,now:Long):LocalCaseRegistry {
        require(confirmed)
        val old=record(id,expectedRevision);require(old.pc==null)
        val case=importedMap(binding,snapshot)[caseRef] ?: throw IllegalArgumentException("Нет такой записи в снимке.")
        val fields=LocalCaseFields.imported(case)
        val manual=requireNotNull(old.fields)
        require(manual.publicUrl!=null && publicIdentity(manual.publicUrl)==publicIdentity(fields.publicUrl) &&
            (manual.uid==null || manual.uid==fields.uid) &&
            (manual.number.isBlank() || manual.number==fields.number) &&
            (manual.court.isBlank() || manual.court==fields.court) &&
            (manual.instance.isBlank() || manual.instance==fields.instance))
        require(entries.none{it.pc?.let{p->p.binding==binding && p.caseRef==caseRef}==true})
        return replace(old,old.copy(fields=fields,pc=link(binding,snapshot,case),publicIdentityCheckedAt=null),now)
    }

    /**
     * Refresh only already linked entries in the same authenticated lineage.
     * Missing or stale records, local notes, archive state and tombstones are
     * retained. A changed URL/UID is a sticky identity conflict until review.
     */
    fun refreshImported(binding:String,snapshot:PersonalReaderSnapshot,now:Long):LocalCaseRegistry {
        require(registryTime(now))
        val byRef=importedMap(binding,snapshot)
        val result=entries.map{old->
            val source=old.pc
            val case=source?.takeIf{it.binding==binding}?.let{byRef[it.caseRef]}
            if(source==null || case==null || old.stage==LocalCaseStage.DELETED ||
                snapshot.generated<source.generated)old
            else if(source.identityConflict) {
                val conflictAt=requireNotNull(source.conflictGenerated)
                if(snapshot.generated<=conflictAt)old else old.copy(
                    pc=source.copy(conflictGenerated=snapshot.generated),
                    revision=Math.addExact(old.revision,1),updatedAt=maxOf(now,old.updatedAt))
            } else {
                val fields=LocalCaseFields.imported(case)
                val freshLink=link(binding,snapshot,case)
                // Explicitly imported public facts remain local if a later basic
                // snapshot omits details; preserve their own observation timestamp.
                val link=if(freshLink.publicDetails==null && source.publicDetails!=null)
                    freshLink.copy(publicDetails=if(freshLink.hearing==source.hearing)source.publicDetails else
                        source.publicDetails.copy(hearingType="unknown",hearingDate=null,hearingTime=null,room=""),
                        publicDetailsGenerated=source.publicDetailsGenerated) else freshLink
                val previous=requireNotNull(old.fields)
                val conflict=publicIdentity(previous.publicUrl)!=publicIdentity(fields.publicUrl) || previous.uid!=fields.uid ||
                    (snapshot.generated==source.generated && (fields!=previous || link.hearing!=source.hearing ||
                        (freshLink.publicDetails!=null && source.publicDetails!=null && source.publicDetailsGenerated==snapshot.generated && freshLink.publicDetails!=source.publicDetails)))
                val candidate=if(conflict)old.copy(pc=source.copy(identityConflict=true,conflictGenerated=snapshot.generated))
                    else old.copy(fields=fields,pc=link)
                if(candidate==old)old else candidate.copy(revision=Math.addExact(old.revision,1),
                    updatedAt=maxOf(now,old.updatedAt))
            }
        }
        return next(result)
    }

    /** Only an explicit review of the still-linked exact ref can resolve drift. */
    fun resolveConflict(id:String,expectedRevision:Long,binding:String,snapshot:PersonalReaderSnapshot,
                        confirmed:Boolean,now:Long):LocalCaseRegistry {
        require(confirmed)
        val old=record(id,expectedRevision)
        val source=requireNotNull(old.pc)
        require(source.binding==binding && source.identityConflict && snapshot.generated>=requireNotNull(source.conflictGenerated))
        val case=importedMap(binding,snapshot)[source.caseRef] ?: throw IllegalArgumentException("Нет такой записи в снимке.")
        val fields=LocalCaseFields.imported(case)
        checkUrl(fields,id)
        return replace(old,old.copy(fields=fields,pc=link(binding,snapshot,case)),now)
    }

    /** Candidate for the existing public monitor, NOT a completed check. The
     * monitor's own support/identity validation and explicit start still apply.
     * The derived local ref never aliases a raw source PC ID or changes on edits.
     */
    fun monitorCandidate(id:String):PersonalReaderCase? {
        val record=find(id)?.takeIf{it.stage==LocalCaseStage.ACTIVE && it.pc?.identityConflict!=true} ?: return null
        val fields=requireNotNull(record.fields)
        if(fields.publicUrl==null || fields.number.isBlank() || fields.court.isBlank())return null
        val ref=MessageDigest.getInstance("SHA-256")
            .digest("courtmon-local-registry/1|$registryId|$id".toByteArray(Charsets.UTF_8))
            .joinToString(""){"%02x".format(it.toInt() and 255)}
        return PersonalReaderCase(fields.number,fields.court,fields.instance,record.pc?.hearing.orEmpty(),
            ref,fields.publicUrl,fields.uid)
    }

    companion object {
        fun create()=LocalCaseRegistry(UUID.randomUUID().toString()).validated()
    }
}

class LocalCaseRegistryException:Exception("Не удалось прочитать или сохранить локальный реестр.")

/** One Android owner must bind this to a dedicated noBackupFilesDir AtomicFile
 * and its own Keystore alias, not a pairing/monitor/calendar key or file.
 * The storage contract requires atomic writes: failure leaves the prior blob.
 * No cloud export, PC write, sync, network call or automatic erase on logout.
 */
class EncryptedLocalCaseRegistryStore(private val storage:PersonalReaderStorage,private val cipher:PairingCipher) {
    private val json=Json{ignoreUnknownKeys=false;isLenient=false}
    @Synchronized fun load():LocalCaseRegistry? {
        return try{
            val blob=storage.read() ?: return null
            require(blob.size in 28..MAX_ENCRYPTED_BYTES)
            val data=cipher.open(blob)
            require(data.size<=MAX_BYTES)
            val text=Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(data)).toString()
            json.decodeFromString(LocalCaseRegistry.serializer(),text).validated()
        }catch(_:Exception){throw LocalCaseRegistryException()}
    }

    private fun write(state:LocalCaseRegistry) {
        val data=json.encodeToString(LocalCaseRegistry.serializer(),state.validated()).toByteArray(Charsets.UTF_8)
        require(data.size<=MAX_BYTES)
        val blob=cipher.seal(data)
        require(blob.size in 28..MAX_ENCRYPTED_BYTES)
        storage.write(blob)
    }

    /** Opening a new empty registry is explicit; a corrupt existing blob is
     * never replaced with an empty registry.
     */
    @Synchronized fun openOrCreate():LocalCaseRegistry {
        return try{
            load() ?: LocalCaseRegistry.create().also{write(it)}
        }catch(_:Exception){throw LocalCaseRegistryException()}
    }

    /** Single writer per store. Stale screens cannot overwrite a newer edit. */
    @Synchronized fun update(expectedGeneration:Long,edit:(LocalCaseRegistry)->LocalCaseRegistry):LocalCaseRegistry {
        return try{
            val current=load() ?: throw IllegalStateException()
            require(current.generation==expectedGeneration)
            val result=edit(current).validated()
            require(result.registryId==current.registryId)
            if(result==current)return current
            require(result.generation==Math.addExact(current.generation,1))
            write(result)
            result
        }catch(_:Exception){throw LocalCaseRegistryException()}
    }

    @Synchronized fun eraseRegistry(confirmed:Boolean,registryId:String) {
        try{
            require(confirmed && load()?.registryId==registryId)
            storage.delete()
            require(storage.read()==null)
        }catch(_:Exception){throw LocalCaseRegistryException()}
    }

    companion object {
        const val MAX_BYTES=16*1024*1024
        const val MAX_ENCRYPTED_BYTES=MAX_BYTES+28
    }
}
