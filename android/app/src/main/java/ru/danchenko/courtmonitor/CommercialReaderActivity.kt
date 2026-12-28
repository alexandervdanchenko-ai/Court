package ru.danchenko.courtmonitor

import android.app.Activity
import android.app.AlertDialog
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputFilter
import android.text.InputType
import android.text.method.PasswordTransformationMethod
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.ArrayAdapter
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.TextView
import java.time.Instant
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.atomic.AtomicLong
import ru.danchenko.courtmonitor.core.CommercialAgendaClock
import ru.danchenko.courtmonitor.core.CommercialAgendaPeriod
import ru.danchenko.courtmonitor.core.CommercialPublicAgenda
import ru.danchenko.courtmonitor.core.CommercialPublicCaseRow
import ru.danchenko.courtmonitor.core.CommercialReaderDisplay
import ru.danchenko.courtmonitor.core.CommercialReaderDisplayPolicy
import ru.danchenko.courtmonitor.core.CommercialReaderGrant
import ru.danchenko.courtmonitor.core.PersonalReadException
import ru.danchenko.courtmonitor.core.PersonalReadKind
import ru.danchenko.courtmonitor.core.PersonalReaderCursor
import ru.danchenko.courtmonitor.core.PersonalReaderResult

/** Disabled draft. No old firm activation, LAN, writing, local persistence or automatic requests. */
class CommercialReaderActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private val ui = Handler(Looper.getMainLooper())
    private val generation = AtomicLong()
    private var allowed = false
    private var resumed = false
    private var pending: Future<*>? = null
    private var grant: CommercialReaderGrant? = null
    private var result: PersonalReaderResult? = null
    private lateinit var input: EditText
    private lateinit var submit: Button
    private lateinit var refresh: Button
    private lateinit var disconnect: Button
    private lateinit var status: TextView
    private lateinit var rows: ListView
    private lateinit var modes: FrameLayout
    private lateinit var modeTabs: RadioGroup
    private lateinit var modeButton: Button
    private val periodLabels = listOf("Дела", "День", "Неделя", "Месяц")
    private lateinit var dateBar: LinearLayout
    private lateinit var dateLabel: TextView
    private lateinit var summary: TextView
    private var period = CommercialAgendaPeriod.CASES
    private var anchor = CommercialPublicAgenda.referenceDate(Instant.now())
    private var detail: AlertDialog? = null
    private val expire = object : Runnable {
        override fun run() {
            if (!resumed || !allowed || result == null) return
            if (result != null && display() == CommercialReaderDisplay.HIDDEN) {
                clearSession()
                status.setText(R.string.commercial_reader_expired)
                return
            }
            ui.postDelayed(this, 1000L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        allowed = CommercialReaderGrant.available(BuildConfig.COMMERCIAL_READER_EXPERIMENTAL,
            BuildConfig.COMMERCIAL_READER_ORIGIN)
        if (!allowed) { finish(); return }
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        layout.addView(label(getString(R.string.commercial_reader_title), 22f))
        layout.addView(label(getString(R.string.commercial_reader_intro), 14f))
        input = EditText(this).apply {
            hint = getString(R.string.commercial_reader_code_hint)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD or
                InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            transformationMethod = PasswordTransformationMethod.getInstance()
            imeOptions = EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
            isSaveEnabled = false
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
            filters = arrayOf(InputFilter.LengthFilter(2048))
            maxLines = 2
        }
        layout.addView(input)
        submit = action(R.string.commercial_reader_review) { submitCode() }
        refresh = action(R.string.commercial_reader_refresh) { refreshNow() }
        disconnect = action(R.string.commercial_reader_disconnect) {
            clearSession(); status.setText(R.string.commercial_reader_hidden)
        }
        layout.addView(submit); layout.addView(refresh); layout.addView(disconnect)
        status = label(getString(R.string.commercial_reader_hidden), 15f).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            isSaveEnabled = false
        }
        layout.addView(status)
        modeTabs = RadioGroup(this).apply {
            orientation = RadioGroup.HORIZONTAL
            isSaveEnabled = false
        }
        val periods = CommercialAgendaPeriod.values()
        val tabs = periods.mapIndexed { index, mode ->
            RadioButton(this).apply {
                id = View.generateViewId()
                text = periodLabels[index]
                textSize = 12f
                minHeight = dp(48)
                isSaveEnabled = false
                contentDescription = periodLabels[index]
                setOnClickListener { selectPeriod(mode) }
                modeTabs.addView(this, RadioGroup.LayoutParams(0, -2, 1f))
            }
        }
        modeButton = Button(this).apply {
            isSaveEnabled = false
            isAllCaps = false
            setSingleLine(false)
            ellipsize = null
            textSize = 14f
            minHeight = dp(48)
            setOnClickListener { showPeriods() }
        }
        syncPeriodControls()
        // Each weighted tab must fit the widest label including its radio indicator.
        val tabWidth = tabs.maxOf {
            it.measure(View.MeasureSpec.UNSPECIFIED, View.MeasureSpec.UNSPECIFIED)
            maxOf(dp(48), it.measuredWidth)
        }
        modes = object : FrameLayout(this) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                val compact = View.MeasureSpec.getSize(widthMeasureSpec) < tabWidth * tabs.size
                modeTabs.visibility = if (compact) View.GONE else View.VISIBLE
                modeButton.visibility = if (compact) View.VISIBLE else View.GONE
                super.onMeasure(widthMeasureSpec, heightMeasureSpec)
            }
        }
        modes.addView(modeTabs, -1, -2)
        modes.addView(modeButton, -1, -2)
        layout.addView(modes)
        dateBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; isSaveEnabled = false }
        val previous = Button(this).apply {
            text = "‹"; contentDescription = "Предыдущий период"; minHeight = dp(48)
            setOnClickListener { shiftDate(-1) }
        }
        dateLabel = label("", 14f).apply { gravity = android.view.Gravity.CENTER; isSaveEnabled = false }
        val next = Button(this).apply {
            text = "›"; contentDescription = "Следующий период"; minHeight = dp(48)
            setOnClickListener { shiftDate(1) }
        }
        dateBar.addView(previous, LinearLayout.LayoutParams(dp(48), -2))
        dateBar.addView(dateLabel, LinearLayout.LayoutParams(0, -1, 1f))
        dateBar.addView(next, LinearLayout.LayoutParams(dp(48), -2))
        layout.addView(dateBar)
        summary = label("", 14f)
        layout.addView(summary)
        rows = ListView(this).apply { isSaveEnabled = false; dividerHeight = dp(1) }
        layout.addView(rows, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        setContentView(layout)
        hideRows()
        setButtons(false)
    }

    private fun submitCode() {
        if (!resumed || !allowed || pending != null) return
        val code = input.text.toString().trim()
        input.text.clear()
        clearSession()
        val candidate = try {
            CommercialReaderGrant.admit(BuildConfig.COMMERCIAL_READER_EXPERIMENTAL,
                BuildConfig.COMMERCIAL_READER_ORIGIN, code)
        } catch (_: PersonalReadException) {
            status.setText(R.string.commercial_reader_bad_code); return
        }
        read(candidate, null)
    }

    private fun refreshNow() {
        val candidate = grant ?: return
        if (!resumed || !allowed || pending != null) return
        if (display() == CommercialReaderDisplay.HIDDEN) {
            clearSession(); status.setText(R.string.commercial_reader_expired); return
        }
        read(candidate, result?.cursor)
    }

    private fun read(candidate: CommercialReaderGrant, previous: PersonalReaderCursor?) {
        if (!resumed || !allowed || pending != null) return
        // The previous view is removed during every explicit refresh. No offline commercial copy.
        ui.removeCallbacks(expire)
        result = null
        hideRows()
        val ticket = generation.incrementAndGet()
        setButtons(true)
        status.setText(R.string.commercial_reader_loading)
        pending = worker.submit {
            if (generation.get() != ticket || Thread.currentThread().isInterrupted) return@submit
            try {
                val fresh = candidate.read(previous)
                ui.post {
                    if (!resumed || generation.get() != ticket) return@post
                    pending = null
                    if (CommercialReaderDisplayPolicy.state(fresh, now()) == CommercialReaderDisplay.HIDDEN) {
                        clearSession(); status.setText(R.string.commercial_reader_expired); return@post
                    }
                    grant = candidate
                    result = fresh
                    render()
                    ui.removeCallbacks(expire)
                    expire.run()
                    setButtons(false)
                }
            } catch (error: Exception) {
                val message = if (error is PersonalReadException && error.kind == PersonalReadKind.ACCESS_DENIED)
                    R.string.commercial_reader_denied else R.string.commercial_reader_failed
                ui.post {
                    if (!resumed || generation.get() != ticket) return@post
                    clearSession()
                    status.setText(message)
                }
            }
        }
    }

    private fun render() {
        val value = result ?: return
        val source = value.snapshot?.cases.orEmpty()
        when (display()) {
            CommercialReaderDisplay.HIDDEN -> { clearSession(); status.setText(R.string.commercial_reader_expired); return }
            CommercialReaderDisplay.NO_SNAPSHOT -> {
                hideRows(); status.setText(R.string.commercial_reader_no_snapshot); return
            }
            CommercialReaderDisplay.CURRENT -> status.text = getString(R.string.commercial_reader_count, source.size)
            CommercialReaderDisplay.STALE -> status.text = getString(R.string.commercial_reader_stale, source.size)
        }
        val agenda = CommercialPublicAgenda.create(source) ?: run {
            clearSession(); status.setText(R.string.commercial_reader_failed); return
        }
        val selection = agenda.select(period, anchor)
        val rowsData = selection.rows
        modes.visibility = View.VISIBLE
        dateBar.visibility = if (period == CommercialAgendaPeriod.CASES) View.GONE else View.VISIBLE
        dateLabel.text = periodLabel()
        summary.text = "Записей: ${rowsData.size} • Дата не подтверждена: ${selection.unknownDateCount}"
        summary.visibility = View.VISIBLE
        rows.adapter = object : BaseAdapter() {
            override fun getCount() = rowsData.size
            override fun getItem(position: Int) = rowsData[position]
            override fun getItemId(position: Int) = position.toLong()
            override fun getView(position: Int, convertView: View?, parent: ViewGroup?): View {
                val row = convertView as? TextView ?: label("", 16f).apply {
                    setPadding(dp(8), dp(12), dp(8), dp(12)); isSaveEnabled = false; setTextIsSelectable(false)
                }
                row.text = caseText(getItem(position))
                return row
            }
        }
        rows.setOnItemClickListener { _, _, position, _ ->
            if (!viewAdmitted()) return@setOnItemClickListener
            val row = rowsData.getOrNull(position) ?: return@setOnItemClickListener
            detail?.dismiss()
            detail = AlertDialog.Builder(this)
                .setTitle("Сведения о деле")
                .setMessage(caseText(row) + "\nСтороны, тип заседания, зал и ссылка не предоставлены данным источником.")
                .setPositiveButton(android.R.string.ok, null).create().also { dialog ->
                    dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                    dialog.show()
                    dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                }
        }
    }

    private fun caseText(case: CommercialPublicCaseRow): String {
        val unspecified = getString(R.string.commercial_reader_unknown)
        val whenText = case.hearingDate?.let { date ->
            val clock = when (case.clock) {
                CommercialAgendaClock.PROVIDED -> case.hearingTime?.format(DateTimeFormatter.ofPattern("HH:mm", Locale.ROOT)) ?: unspecified
                CommercialAgendaClock.NOT_PROVIDED -> "время не указано"
                else -> "время не подтверждено"
            }
            "${date.format(DateTimeFormatter.ofPattern("dd.MM.uuuu", Locale.ROOT))}, $clock"
        } ?: unspecified
        return getString(R.string.commercial_reader_case_row,
            case.number.ifBlank { unspecified }, case.court.ifBlank { unspecified },
            case.instance.ifBlank { unspecified }, whenText)
    }

    private fun syncPeriodControls() {
        modeTabs.check(modeTabs.getChildAt(period.ordinal).id)
        val label = "Режим: ${periodLabels[period.ordinal]}"
        modeButton.text = "$label\u00a0▾"
        modeButton.contentDescription = label
    }

    private fun selectPeriod(mode: CommercialAgendaPeriod) {
        if (!viewAdmitted() || period == mode) return
        period = mode
        syncPeriodControls()
        render()
    }

    private fun showPeriods() {
        if (!viewAdmitted()) return
        val builder = AlertDialog.Builder(this)
        val choices = object : ArrayAdapter<String>(builder.context,
            android.R.layout.simple_list_item_single_choice, periodLabels) {
            override fun getView(position: Int, convertView: View?, parent: ViewGroup): View {
                return (super.getView(position, convertView, parent) as TextView).apply {
                    layoutParams?.height = ViewGroup.LayoutParams.WRAP_CONTENT
                    setSingleLine(false)
                    ellipsize = null
                    minHeight = dp(48)
                }
            }
        }
        detail?.dismiss()
        detail = builder.setTitle("Режим")
            .setSingleChoiceItems(choices, period.ordinal) { dialog, index ->
                dialog.dismiss()
                selectPeriod(CommercialAgendaPeriod.values()[index])
            }.create().also { dialog ->
                dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                dialog.show()
            }
    }

    private fun periodLabel(): String {
        val format = DateTimeFormatter.ofPattern("dd.MM.uuuu", Locale.ROOT)
        return when (period) {
            CommercialAgendaPeriod.CASES -> ""
            CommercialAgendaPeriod.DAY -> anchor.format(format)
            CommercialAgendaPeriod.WEEK -> anchor.minusDays((anchor.dayOfWeek.value - 1).toLong()).let {
                "${it.format(format)} – ${it.plusDays(6).format(format)}"
            }
            CommercialAgendaPeriod.MONTH -> anchor.format(DateTimeFormatter.ofPattern("MM.uuuu", Locale.ROOT))
        } + " (МСК)"
    }

    private fun viewAdmitted(): Boolean =
        resumed && allowed && result?.snapshot != null && display() != CommercialReaderDisplay.HIDDEN

    private fun shiftDate(delta: Long) {
        if (!viewAdmitted()) return
        anchor = CommercialPublicAgenda.shift(period, anchor, delta)
        render()
    }

    private fun hideRows() {
        detail?.dismiss(); detail = null
        rows.setOnItemClickListener(null)
        rows.adapter = null
        modes.visibility = View.GONE
        dateBar.visibility = View.GONE
        dateLabel.text = ""
        summary.text = ""
        summary.visibility = View.GONE
    }

    private fun display() = CommercialReaderDisplayPolicy.state(result, now())
    private fun now() = System.currentTimeMillis() / 1000L

    private fun clearSession() {
        generation.incrementAndGet()
        ui.removeCallbacks(expire)
        pending?.cancel(true)
        pending = null
        grant = null
        result = null
        if (!allowed || !::rows.isInitialized) return
        hideRows()
        period = CommercialAgendaPeriod.CASES
        anchor = CommercialPublicAgenda.referenceDate(Instant.now())
        syncPeriodControls()
        input.text.clear()
        setButtons(false)
    }

    private fun setButtons(busy: Boolean) {
        input.visibility = if (grant == null) View.VISIBLE else View.GONE
        submit.visibility = if (grant == null) View.VISIBLE else View.GONE
        input.isEnabled = !busy; submit.isEnabled = !busy
        refresh.visibility = if (grant != null) View.VISIBLE else View.GONE
        refresh.isEnabled = !busy
        disconnect.isEnabled = busy || grant != null
    }

    override fun onResume() {
        super.onResume()
        if (!allowed) return
        resumed = true
        ui.removeCallbacks(expire)
        expire.run()
    }

    override fun onPause() {
        resumed = false
        ui.removeCallbacks(expire)
        clearSession()
        if (allowed && ::status.isInitialized) status.setText(R.string.commercial_reader_hidden)
        super.onPause()
    }

    override fun onDestroy() {
        resumed = false
        clearSession()
        ui.removeCallbacksAndMessages(null)
        worker.shutdownNow()
        super.onDestroy()
    }

    private fun label(value: String, size: Float) = TextView(this).apply {
        text = value; textSize = size; setTextColor(getColor(R.color.ink)); isSaveEnabled = false
    }
    private fun action(resource: Int, block: () -> Unit) = Button(this).apply {
        setText(resource); minHeight = dp(48); setOnClickListener { block() }
    }
    private fun dp(value: Int) = (value * resources.displayMetrics.density).toInt()
}
