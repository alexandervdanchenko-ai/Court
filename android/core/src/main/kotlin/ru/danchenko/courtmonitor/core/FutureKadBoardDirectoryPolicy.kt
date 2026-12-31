package ru.danchenko.courtmonitor.core

import java.time.Instant
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneOffset

/** FUTURE contract only. Existing mobile schema5 intentionally omits KAD
 * provenance and an appointment/proceeding key; do not construct this from
 * PersonalCaseDetails, free text, an offline cache or manual partial preview.
 * A future authenticated public-only KAD row projection must supply both the
 * displayed and revalidated current typed event. No network or browser here. */
data class FutureKadAppointment(
    val caseRef:String,val caseNumber:String,val cardUrl:String,
    val eventKey:String,val proceedingId:String,val court:String,val room:String,
    val day:LocalDate,val time:LocalTime?,val status:KadAppointmentStatus
) { override fun toString()="FutureKadAppointment(redacted)" }
enum class KadAppointmentStatus { OPEN,REMOVED,CANCELLED,UNKNOWN }
object FutureKadBoardDirectoryPolicy {
    const val INDEX_URL="https://msk.arbitr.ru/node/15971"
    private const val COURT="Арбитражный суд города Москвы"
    private val CASE=Regex("[АA][0-9]{2,3}-[0-9]{1,9}/[0-9]{4}")
    private val EVENT=Regex("[a-f0-9]{32}")
    private val PROCEEDING=Regex("[A-Za-z0-9_-]{1,128}")
    private val ROOM=Regex("(?:зал(?: судебного заседания)?\\s*)?(?:№\\s*)?([0-9]{4,5})",RegexOption.IGNORE_CASE)
    // Same exact documented directory labels as commercial Windows 6b11818.
    private val rooms="""3037 3057 3040 3091 3044 3094 3048 3098 3049 3104 3052
        4010 4064 4014 4068 4019 4073 4023 4077 4026 4080 4029 4083
        5010 5063 5014 5067 5019 5072 5023 5076 5026 5079 5029 5082
        6010 6063 6014 6067 6019 6072 6023 6076 6029 6079 6082 6026
        7010 7063 7014 7067 7019 7072 7023 7076 7026 7079 7029 7082
        8010 8063 8014 8067 8019 8072 8023 8076 8026 8079 8029 8082
        9010 9063 9014 9067 9019 9072 9023 9076 9026 9079 9029 9082
        10007 10054 10011 10058 10016 10063 11021 11024 11071""".split(Regex("\\s+")).filter{it.isNotBlank()}.toSet()
    private fun room(value:String):String? {
        if(value.length>80 || value.any{it.code<32||it.code==127})return null
        return ROOM.matchEntire(value.trim().replace(Regex("\\s+")," "))?.groupValues?.get(1)?.takeIf{it in rooms}
    }
    /** A future caller must obtain both rows from exact authenticated live
     * evidence (not a flag from user input). Current source row must match in
     * full; unknown time, date, room or proceeding never enables navigation.
     * Only the fixed public directory URL can be returned. */
    fun directoryLink(displayed:FutureKadAppointment?,current:FutureKadAppointment?,
                      liveAuthenticatedCurrent:Boolean,clientNow:Instant):String? {
        if(!liveAuthenticatedCurrent || displayed==null || displayed!=current)return null
        val r=displayed
        if(r.status!=KadAppointmentStatus.OPEN || r.time==null || r.time.second!=0 || r.time.nano!=0 || r.court!=COURT ||
            !PublicMonitorLink.validRef(r.caseRef) || !CASE.matches(r.caseNumber) || !EVENT.matches(r.eventKey)||
            !PROCEEDING.matches(r.proceedingId) || room(r.room)==null)return null
        if(!r.cardUrl.startsWith("https://kad.arbitr.ru/Card/") || PublicMonitorLink.safeUrl(r.cardUrl)!=r.cardUrl)return null
        if(r.day.year !in 1900..9998 || clientNow.atOffset(ZoneOffset.ofHours(3)).toLocalDate()!=r.day)return null
        return INDEX_URL
    }
}
