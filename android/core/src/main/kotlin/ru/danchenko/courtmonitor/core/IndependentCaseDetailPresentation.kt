package ru.danchenko.courtmonitor.core

import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/** Separate read-only phone findings. Never merges stale imported PC parties
 * or infers hearing type, time, room or identity from unrelated observations. */
object IndependentCaseDetailPresentation {
    private val format=DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm").withZone(ZoneId.of("Europe/Moscow"))
    private fun stamp(epoch:Long)=format.format(Instant.ofEpochSecond(epoch))+" (МСК)"
    fun rows(candidate:PersonalReaderCase?,entry:LocalMonitorEntry?):List<PersonalDetailRow> {
        val heading=PersonalDetailRow("Проверка сайта на телефоне","",true)
        val unknown=listOf(heading,PersonalDetailRow("Результат","Нет подтверждённых сведений с телефона."))
        if(candidate==null || entry==null || entry.identityConflict || !PublicCourtMonitor.support(candidate))return unknown
        val cached=entry.case
        if(cached.caseRef!=candidate.caseRef || cached.number!=candidate.number || cached.courtName!=candidate.courtName ||
            cached.instance!=candidate.instance || cached.uid!=candidate.uid || cached.publicUrl!=candidate.publicUrl)return unknown
        val obs=entry.observation
        val out=mutableListOf(heading)
        if(entry.lastAttempt>0)out.add(PersonalDetailRow("Последняя попытка",stamp(entry.lastAttempt)))
        if(entry.lastError!=null)out.add(PersonalDetailRow("Последняя попытка не подтвердила новые сведения",when(entry.lastError){
            "PARTIAL"->"Неполная карточка";"MANUAL_REQUIRED"->"Требуется ручная проверка сайта"
            "IDENTITY_MISMATCH"->"Реквизиты не совпали";"UNAVAILABLE"->"Сайт недоступен";else->"Источник не подтверждён"
        }))
        if(obs==null || obs.caseRef!=candidate.caseRef || obs.publicUrl!=candidate.publicUrl || obs.uid!=candidate.uid)return out+unknown.drop(1)
        out.add(PersonalDetailRow("Последние подтверждённые сведения",stamp(obs.checkedAt)))
        if(obs.status.isNotBlank())out.add(PersonalDetailRow("Состояние",obs.status))
        if(obs.result.isNotBlank())out.add(PersonalDetailRow("Результат",obs.result))
        val hearing=IndependentCalendarProjection.confirmedHearing(candidate,obs)?.case
        // Public MGS roles are separate from imported PC names and from the
        // hearing timestamp. A later partial/missing block never erases them.
        val parties=obs.mgsParties?.takeIf{PublicCourtMonitor.canonicalUrl(obs.publicUrl)!=null}
        if(parties!=null){
            out.add(PersonalDetailRow("Стороны на сайте суда — подтверждено",stamp(parties.checkedAt)))
            if(parties.checkedAt!=obs.checkedAt || entry.lastError!=null || entry.lastAttempt>obs.checkedAt)
                out.add(PersonalDetailRow("Стороны", "Показаны последние подтверждённые имена; новая проверка их не подтвердила."))
        }
        val details=if(parties==null)hearing?.details else
            (hearing?.details ?:PersonalCaseDetails("unknown",null,null,"",emptyList(),emptyList(),false))
                .copy(plaintiffs=parties.plaintiffs,defendants=parties.defendants,participantsComplete=false)
        val detail=PersonalCaseDetailPresentation.fields(candidate.number,candidate.courtName,candidate.instance,
            "",details,obs.publicUrl)
        out.addAll(detail)
        return out
    }
}
