package ru.danchenko.courtmonitor

import android.app.Activity
import android.os.Bundle
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import java.time.LocalDate
import ru.danchenko.courtmonitor.core.CommercialPublicAgenda
import ru.danchenko.courtmonitor.core.PersonalReaderCase

/**
 * Isolated agendaPreview build type only. No real reader, network, incoming
 * arguments, permission prompt, account, storage, QR, data import or credentials.
 * Every case below is fabricated. A fixed synthetic reference date makes the
 * small-screen/font/landscape test repeatable.
 */
class CommercialAgendaPreviewActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window,false)
        val rows = listOf(
            PersonalReaderCase("ТЕСТ-001/2028","Учебный суд","Первая инстанция","2028-02-29 09:15"),
            PersonalReaderCase("ТЕСТ-002/2028","Учебный суд с намеренно длинным наименованием для проверки переноса строки на узком экране","Апелляция","29.02.2028"),
            PersonalReaderCase("ТЕСТ-003/2028","Учебный суд","Кассация","2028-02-29 00:00"),
            PersonalReaderCase("ТЕСТ-004/2028","Учебный суд","Апелляция","2028-02-28 15:30"),
            PersonalReaderCase("ТЕСТ-005/2028","Учебный суд","Первая инстанция","2028-03-01 11:45"),
            PersonalReaderCase("ТЕСТ-006/2028","Учебный суд","Кассация","2028-02-21 12:00"),
            PersonalReaderCase("ТЕСТ-007/2028","Учебный суд","Первая инстанция","2027-02-29"),
            PersonalReaderCase("ТЕСТ-008/2028","Учебный суд","Апелляция",""),
            PersonalReaderCase("ТЕСТ-009/2028","Учебный суд","Первая инстанция","2028-02-29 22:30+03:00"),
            PersonalReaderCase("ТЕСТ-003/2028","Учебный суд","Апелляция","2028-02-29 14:20")
        )
        val agenda = checkNotNull(CommercialPublicAgenda.create(rows))
        val fixture = CommercialPublicAgendaFixtureView.create(this,agenda,LocalDate.of(2028,2,29))
        setContentView(fixture)
        ViewCompat.requestApplyInsets(fixture)
    }
}
