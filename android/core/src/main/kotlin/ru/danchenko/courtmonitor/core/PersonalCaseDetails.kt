package ru.danchenko.courtmonitor.core

import java.time.LocalDate
import kotlinx.serialization.Serializable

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

/** Data-only view projection. Separate party rows permit a virtualized native list
 * for large cases; no arbitrary participant limit and no fabricated role names. */
data class PersonalDetailRow(val label:String,val value:String,val heading:Boolean=false){
    override fun toString()="PersonalDetailRow(redacted)"
}
object PersonalCaseDetailPresentation {
    /** A calendar caption is taken only from explicit typed source fields,
     * never guessed from a case category, legacy hearing text or a room number. */
    fun hearingTypeLabel(details:PersonalCaseDetails?):String=when(details?.hearingType){
        "hearing"->"Судебное заседание";"preliminary"->"Предварительное заседание"
        "conversation"->"Беседа";"interview"->"Собеседование";"preparation"->"Подготовка дела"
        else->"Судебное событие — вид не указан"
    }
    fun hearingRoomLabel(details:PersonalCaseDetails?):String?=details?.room?.takeIf{it.isNotBlank()}?.let{"Зал / кабинет: $it"}
    fun fields(number:String,court:String,instance:String,nextHearing:String,details:PersonalCaseDetails?,url:String?,legacyDate:String?=null,legacyTime:String?=null):List<PersonalDetailRow>{
        val absent="Не указано"
        val d=details?.validated()
        val out=mutableListOf(
            PersonalDetailRow("Номер дела",number.ifBlank{absent}),
            PersonalDetailRow("Суд",court.ifBlank{absent}),
            PersonalDetailRow("Инстанция",instance.ifBlank{absent}),
            PersonalDetailRow("Вид заседания",when(d?.hearingType){
                "hearing"->"Судебное заседание";"preliminary"->"Предварительное заседание"
                "conversation"->"Беседа";"interview"->"Собеседование";"preparation"->"Подготовка дела";else->absent}),
            PersonalDetailRow("Дата",(d?.hearingDate ?: legacyDate)?.let{formatDate(it)} ?: absent),
            PersonalDetailRow("Время",(if(d?.hearingDate!=null)d.hearingTime else legacyTime) ?: absent),
            PersonalDetailRow("Зал / кабинет",d?.room?.ifBlank{absent} ?: absent),
        )
        if(d?.hearingDate==null && legacyDate==null && nextHearing.isNotBlank())out.add(PersonalDetailRow("Ближайшее заседание из снимка",nextHearing))
        fun parties(label:String,names:List<String>,total:Int?){
            val count=if(total!=null)" ($total)" else if(names.isNotEmpty())" (${names.size})" else ""
            out.add(PersonalDetailRow(label+count,"",true))
            if(names.isEmpty())out.add(PersonalDetailRow("",if(d?.participantsComplete==true)"Не указаны" else "Нет подтверждённых сведений"))
            else names.forEach{out.add(PersonalDetailRow("",it))}
        }
        parties("Истцы",d?.plaintiffs.orEmpty(),d?.plaintiffTotal)
        parties("Ответчики",d?.defendants.orEmpty(),d?.defendantTotal)
        if(d?.participantsComplete!=true)out.add(PersonalDetailRow("Участники","Публичные сведения неполные или ещё не переданы."))
        out.add(PersonalDetailRow("Официальная карточка",PublicMonitorLink.safeUrl(url) ?: "Ссылка не передана"))
        return out
    }
    private fun formatDate(iso:String)=iso.substring(8,10)+"."+iso.substring(5,7)+"."+iso.substring(0,4)
}
