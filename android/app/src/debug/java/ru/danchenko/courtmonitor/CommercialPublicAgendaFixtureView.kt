package ru.danchenko.courtmonitor

import android.app.AlertDialog
import android.content.Context
import android.view.View
import android.view.ViewGroup
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.Spinner
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.updatePadding
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import ru.danchenko.courtmonitor.core.CommercialAgendaClock
import ru.danchenko.courtmonitor.core.CommercialAgendaPeriod
import ru.danchenko.courtmonitor.core.CommercialPublicAgenda
import ru.danchenko.courtmonitor.core.CommercialPublicCaseRow

/** Debug-only, deliberately unreferenced visual fixture. No Activity, route,
 * transport, credentials, grant, persistent state or actual calendar export.
 * Input must be a synthetic agenda only. Never call this from production UI. */
internal object CommercialPublicAgendaFixtureView {
    fun create(context: Context, agenda: CommercialPublicAgenda, today: LocalDate,
               allowedModes: List<CommercialAgendaPeriod> = CommercialAgendaPeriod.entries,
               ownsInsets: Boolean = true): ListView {
        require(allowedModes.isNotEmpty() && allowedModes.distinct().size == allowedModes.size)
        fun dp(n: Int) = (n * context.resources.displayMetrics.density + 0.5f).toInt()
        fun text(value: String, size: Float) = TextView(context).apply {
            this.text = value; textSize = size
            setTextColor(context.getColor(R.color.ink))
            setPadding(dp(16),dp(8),dp(16),dp(8))
            isSaveEnabled = false
        }
        val dateFormat = DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale.ROOT)
        fun caseText(row: CommercialPublicCaseRow, agendaOrder: Boolean = false): String {
            val missing = "Не указано"
            val date = row.hearingDate?.format(dateFormat) ?: if (row.dateUnrecognized)
                "Дата не распознана" else "Дата не указана"
            val clock = when (row.clock) {
                CommercialAgendaClock.PROVIDED -> row.hearingTime?.toString().orEmpty()
                CommercialAgendaClock.NOT_PROVIDED -> "Время не указано"
                CommercialAgendaClock.UNCONFIRMED -> "Время не подтверждено"
                null -> ""
            }
            val facts = listOf("№ " + row.number.ifBlank { missing },row.court.ifBlank { missing },
                "Инстанция: " + row.instance.ifBlank { missing })
            val whenText = listOf(date,clock).filter { it.isNotBlank() }.joinToString(" · ")
            return (if (agendaOrder) listOf(whenText) + facts else facts + whenText).joinToString("\n")
        }
        val list = ListView(context).apply {
            isSaveEnabled = false; isSaveFromParentEnabled = false; dividerHeight = dp(1)
            setBackgroundColor(context.getColor(R.color.surface))
        }
        val header = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            addView(text("ТЕСТОВЫЙ ЭКРАН · Судебные дела и календарь",22f))
            addView(text("Только ближайшие заседания из снимка. Не история и не подтверждение текущего мониторинга. Часовой пояс заседания не передан; даты и время показаны как в источнике. Сегодня — по Москве.",15f))
        }
        val modes = allowedModes
        val modeNames = mapOf(CommercialAgendaPeriod.CASES to "Дела", CommercialAgendaPeriod.DAY to "День",
            CommercialAgendaPeriod.WEEK to "Неделя", CommercialAgendaPeriod.MONTH to "Месяц")
        val mode = Spinner(context).apply {
            adapter = ArrayAdapter(context,android.R.layout.simple_spinner_dropdown_item,
                modes.map { modeNames.getValue(it) })
            contentDescription = "Режим просмотра"; minimumHeight = dp(48)
            isSaveEnabled = false
        }
        if (modes.size > 1) header.addView(mode)
        val periodTitle = text("",17f)
        header.addView(periodTitle)
        val controls = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
        var anchor = today
        var period = modes.first()
        var selection = agenda.select(period,anchor)
        val count = text("",15f).apply { accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        val adapter = object : BaseAdapter() {
            override fun getCount() = selection.rows.size
            override fun getItem(position: Int) = selection.rows[position]
            override fun getItemId(position: Int) = position.toLong()
            override fun getView(position: Int, convertView: View?, parent: ViewGroup?): View =
                (convertView as? TextView ?: text("",16f)).apply {
                    text = caseText(getItem(position),period != CommercialAgendaPeriod.CASES); minimumHeight = dp(48)
                }
        }
        fun render() {
            selection = agenda.select(period,anchor)
            controls.visibility = if (period == CommercialAgendaPeriod.CASES) View.GONE else View.VISIBLE
            periodTitle.text = when(period) {
                CommercialAgendaPeriod.CASES -> "Все дела снимка"
                CommercialAgendaPeriod.DAY -> anchor.format(dateFormat)
                CommercialAgendaPeriod.WEEK -> anchor.minusDays((anchor.dayOfWeek.value-1).toLong()).let {
                    it.format(dateFormat) + " — " + it.plusDays(6).format(dateFormat)
                }
                CommercialAgendaPeriod.MONTH -> anchor.format(DateTimeFormatter.ofPattern("LLLL uuuu",Locale("ru")))
            }
            count.text = "Записей в этом представлении: " + selection.rows.size +
                ". Без распознанной даты: " + selection.unknownDateCount +
                ". Пустой список не означает отсутствия судебных событий."
            adapter.notifyDataSetChanged()
        }
        fun action(label: String, block: () -> Unit) = Button(context).apply {
            text = label; minimumHeight = dp(48); isAllCaps = false
            isSaveEnabled = false
            setOnClickListener { block() }
        }
        controls.addView(action("Предыдущий период") { anchor = CommercialPublicAgenda.shift(period,anchor,-1); render() })
        controls.addView(action("Сегодня") { anchor = today; render() })
        controls.addView(action("Следующий период") { anchor = CommercialPublicAgenda.shift(period,anchor,1); render() })
        header.addView(controls)
        header.addView(count)
        // The entire header scrolls with the virtualized rows, not a weighted
        // list squeezed beneath fixed controls at narrow/landscape/high font.
        list.addHeaderView(header,null,false)
        list.adapter = adapter
        list.onItemClickListener = AdapterView.OnItemClickListener { _,_,position,_ ->
            (list.getItemAtPosition(position) as? CommercialPublicCaseRow)?.let {
                AlertDialog.Builder(context).setTitle("Карточка дела · тест")
                    .setMessage(caseText(it) + "\n\nТолько сведения из снимка. Иные реквизиты не предоставлены.")
                    .setPositiveButton("Закрыть",null).show()
            }
        }
        mode.onItemSelectedListener = object : AdapterView.OnItemSelectedListener {
            override fun onItemSelected(parent: AdapterView<*>?, view: View?, position: Int, id: Long) {
                period = modes[position]; render()
            }
            override fun onNothingSelected(parent: AdapterView<*>?) = Unit
        }
        // The fixture owns its root; the eventual Activity must arrange edge-to-edge.
        if (ownsInsets) ViewCompat.setOnApplyWindowInsetsListener(list) { view,insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            view.updatePadding(left=bars.left, top=bars.top, right=bars.right, bottom=maxOf(bars.bottom,ime.bottom))
            insets
        }
        if (ownsInsets) ViewCompat.requestApplyInsets(list)
        render()
        return list
    }
}
