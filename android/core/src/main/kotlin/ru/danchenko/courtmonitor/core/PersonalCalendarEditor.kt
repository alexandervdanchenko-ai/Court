package ru.danchenko.courtmonitor.core

import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId

/** No Android or I/O dependencies; typed form edits are converted before storage. */
data class PersonalCalendarEditor(
    val kind:String="task",val title:String="",val notes:String="",
    val timing:String="day",val day:String="",val lastDay:String="",
    val startTime:String="",val endTime:String="",val zone:String="Europe/Moscow",
    val due:String="",val status:String="open",val reminders:String="",val location:String="",
    val category:String="",val caseRef:String?=null,
) {
    override fun toString()="PersonalCalendarEditor(redacted)"
    private fun date(value:String)=value.trim().takeIf{it.isNotEmpty()}?.let{
        require(Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}").matches(it));LocalDate.parse(it)
    }
    private fun moment(date:LocalDate,raw:String,zone:ZoneId):String {
        val time=LocalTime.parse(raw.trim())
        val local=LocalDateTime.of(date,time)
        val offsets=zone.rules.getValidOffsets(local)
        require(offsets.size==1){"Неоднозначное или отсутствующее время в выбранном часовом поясе."}
        return OffsetDateTime.of(local,offsets.single()).toString()
    }
    fun draft():PersonalCalendarDraft {
        require(kind in setOf("task","meeting","note") && timing in setOf("none","day","timed"))
        require(title.isNotBlank()){"Введите название."}
        val first=if(timing=="none")null else requireNotNull(date(day)){"Укажите дату начала."}
        val last=if(timing=="none")null else date(lastDay)
        require(last==null || first!=null && last>=first){"Дата окончания раньше начала."}
        var start:String?=null;var end:String?=null;var tzid:String?=null
        if(timing=="timed"){
            require(zone.trim() in ZoneId.getAvailableZoneIds()){"Укажите IANA часовой пояс."}
            val z=ZoneId.of(zone.trim());tzid=z.id
            val firstDate=requireNotNull(first)
            start=moment(firstDate,startTime,z)
            end=moment(last?:firstDate,endTime,z)
            require(OffsetDateTime.parse(end).toInstant()>OffsetDateTime.parse(start).toInstant()){"Окончание должно быть позже начала."}
        }
        val offsets=if(reminders.isBlank())emptyList() else reminders.split(',').map{it.trim().toInt()}
        require(offsets.size<=8 && offsets.all{it in 0..43200}){"До 8 напоминаний, каждое от 0 до 43200 минут."}
        val deadline=date(due)?.toString()
        require(kind=="task" || deadline==null){"Срок есть только у задачи."}
        require(kind!="meeting" || timing!="none"){"У встречи должна быть дата."}
        require(status!="completed" || kind=="task"){"Завершить можно только задачу."}
        require(offsets.isEmpty() || first!=null || deadline!=null){"Для напоминания нужна дата."}
        return PersonalCalendarDraft(kind,title.trim(),notes,
            day=first?.toString()?.takeIf{timing=="day"},dayEnd=last?.toString()?.takeIf{timing=="day"},
            start=start,end=end,tzid=tzid,due=deadline,caseRef=caseRef,status=status,category=category,
            location=location,reminders=offsets.distinct().sorted()).validated()
    }
    companion object {
        fun create(day:LocalDate)=PersonalCalendarEditor(day=day.toString(),lastDay="")
        fun from(draft:PersonalCalendarDraft):PersonalCalendarEditor {
            val a=draft.start?.let{OffsetDateTime.parse(it)}
            val b=draft.end?.let{OffsetDateTime.parse(it)}
            return PersonalCalendarEditor(draft.kind,draft.title,draft.notes,
                if(a!=null)"timed" else if(draft.day!=null)"day" else "none",
                a?.toLocalDate()?.toString()?:draft.day.orEmpty(),b?.toLocalDate()?.toString()?:draft.dayEnd.orEmpty(),
                a?.toLocalTime()?.toString().orEmpty(),b?.toLocalTime()?.toString().orEmpty(),
                draft.tzid?:"Europe/Moscow",draft.due.orEmpty(),draft.status,draft.reminders.joinToString(","),
                draft.location,draft.category,draft.caseRef)
        }
    }
}
