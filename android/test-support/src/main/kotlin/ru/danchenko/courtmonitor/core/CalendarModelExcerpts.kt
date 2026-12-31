package ru.danchenko.courtmonitor.core

import java.time.LocalDate
import kotlinx.serialization.Serializable

// Exact source declaration excerpts for synthetic calendar tests only.
// No transport, reader session, record storage or presentation adapters compiled.
@Serializable
data class PersonalReaderCase(val number:String,val courtName:String,val instance:String,val nextHearing:String,
    val caseRef:String?=null,val publicUrl:String?=null,val uid:String?=null,val details:PersonalCaseDetails?=null) {
    override fun toString() = "PersonalReaderCase(redacted)"
}

/** Public case facts only. Never local client/contact notes, representatives,
 * documents or credentials. Empty or incomplete roles are not inferred. */
@Serializable
data class PersonalCaseDetails(
    val hearingType:String,
    val hearingDate:String?,
    val hearingTime:String?,
    val room:String,
    val plaintiffs:List<String>,
    val defendants:List<String>,
    val participantsComplete:Boolean,
    val plaintiffTotal:Int?=null,
    val defendantTotal:Int?=null,
) {
    override fun toString()="PersonalCaseDetails(redacted)"
    internal fun validated():PersonalCaseDetails {
        require(hearingType in setOf("hearing","preliminary","conversation","interview","preparation","unknown"))
        if(hearingDate!=null){
            require(hearingDate.matches(Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}")))
            require(LocalDate.parse(hearingDate).year in 1900..9998)
        }
        require(hearingTime==null || (hearingDate!=null && hearingTime.matches(Regex("(?:[01][0-9]|2[0-3]):[0-5][0-9]"))))
        require(safe(room,false) && plaintiffs.all{safe(it,true)} && defendants.all{safe(it,true)})
        require(plaintiffTotal==null || (plaintiffTotal>=plaintiffs.size && (!participantsComplete || plaintiffTotal==plaintiffs.size)))
        require(defendantTotal==null || (defendantTotal>=defendants.size && (!participantsComplete || defendantTotal==defendants.size)))
        return this
    }
    companion object {
        private fun safe(value:String,nonempty:Boolean)=Character.codePointCount(value,0,value.length)<=512 &&
            (!nonempty || value.isNotEmpty()) && value==value.trim() && value.none{it.code<32 || it.code==127 ||
                it.code in 0x202a..0x202e || it.code in 0x2066..0x2069}
    }
}

