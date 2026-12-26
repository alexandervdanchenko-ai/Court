package ru.danchenko.courtmonitor

import android.app.Activity
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.LinearLayout
import android.widget.FrameLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.updatePadding
import ru.danchenko.courtmonitor.core.CommercialAgendaPeriod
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
        val today = LocalDate.of(2028,2,29)
        val cases = CommercialPublicAgendaFixtureView.create(this, agenda, today,
            allowedModes = listOf(CommercialAgendaPeriod.CASES), ownsInsets = false)
        val calendar = CommercialPublicAgendaFixtureView.create(this, agenda, today,
            allowedModes = listOf(CommercialAgendaPeriod.DAY, CommercialAgendaPeriod.WEEK,
                CommercialAgendaPeriod.MONTH), ownsInsets = false)
        fun dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(getColor(R.color.surface))
        }
        val host = FrameLayout(this)
        host.addView(cases, FrameLayout.LayoutParams(-1, -1))
        host.addView(calendar, FrameLayout.LayoutParams(-1, -1))
        root.addView(host, LinearLayout.LayoutParams(-1, 0, 1f))

        val bottom = RadioGroup(this).apply {
            orientation = RadioGroup.HORIZONTAL
            setPadding(dp(8), dp(4), dp(8), dp(4))
            setBackgroundColor(android.graphics.Color.WHITE)
        }
        fun tab(label: String) = RadioButton(this).apply {
            id = View.generateViewId()
            text = label
            textSize = 14f
            isSingleLine = false
            minHeight = dp(48)
            minimumWidth = 0
            minWidth = 0
            gravity = Gravity.CENTER_VERTICAL
            setTextColor(getColor(R.color.ink))
            isSaveEnabled = false
        }
        val casesTab = tab("Дела")
        val calendarTab = tab("Календарь")
        listOf(casesTab, calendarTab).forEach {
            bottom.addView(it, RadioGroup.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        }
        fun showCases(selectedCases: Boolean) {
            cases.visibility = if (selectedCases) View.VISIBLE else View.GONE
            calendar.visibility = if (selectedCases) View.GONE else View.VISIBLE
        }
        bottom.setOnCheckedChangeListener { _, checkedId -> showCases(checkedId == casesTab.id) }
        bottom.check(casesTab.id)
        showCases(true)
        root.addView(bottom, LinearLayout.LayoutParams(-1, ViewGroup.LayoutParams.WRAP_CONTENT))
        // Root takes inset ownership so the selected list and bottom controls
        // are never hidden by the system navigation bar or padded twice.
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            view.updatePadding(left = bars.left, top = bars.top, right = bars.right,
                bottom = maxOf(bars.bottom, ime.bottom))
            insets
        }
        setContentView(root)
        ViewCompat.requestApplyInsets(root)
    }
}
