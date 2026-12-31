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
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.time.Instant
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.atomic.AtomicLong
import ru.danchenko.courtmonitor.core.CommercialAgendaAnchor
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
    private lateinit var inputLabel: TextView
    private lateinit var input: EditText
    private lateinit var submit: Button
    private lateinit var refresh: Button
    private lateinit var disconnect: Button
    private lateinit var status: TextView
    private lateinit var rows: ListView
    private lateinit var modes: RadioGroup
    private lateinit var dateBar: LinearLayout
    private lateinit var dateLabel: TextView
    private lateinit var summary: TextView
    private var period = CommercialAgendaPeriod.CASES
    private var anchor = CommercialAgendaAnchor.current(Instant.now())
    private var detail: AlertDialog? = null
    private val expire = object : Runnable {
        override fun run() {
            if (!resumed || !allowed) return
            val value = result ?: return
            when (val state = display()) {
                CommercialReaderDisplay.HIDDEN -> {
                    clearSession()
                    status.setText(R.string.commercial_reader_expired)
                    return
                }
                CommercialReaderDisplay.CURRENT, CommercialReaderDisplay.STALE -> {
                    if (synchronizeAgendaDate()) {
                        detail?.dismiss(); detail = null
                        render()
                    } else updateSnapshotStatus(state, value.snapshot?.cases?.size ?: 0)
                }
                CommercialReaderDisplay.NO_SNAPSHOT -> Unit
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
        WindowCompat.setDecorFitsSystemWindows(window, false)
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(12), dp(16), dp(12))
        }
        layout.addView(label(getString(R.string.commercial_reader_title), 22f).apply {
            ViewCompat.setAccessibilityHeading(this, true)
        })
        layout.addView(label(getString(R.string.commercial_reader_intro), 14f))
        inputLabel = label(getString(R.string.commercial_reader_code_label), 14f).apply {
            id = R.id.commercial_reader_code_label
            labelFor = R.id.commercial_reader_code_input
            isSaveEnabled = false
        }
        layout.addView(inputLabel)
        input = EditText(this).apply {
            id = R.id.commercial_reader_code_input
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
        modes = RadioGroup(this).apply {
            orientation = RadioGroup.HORIZONTAL
            isSaveEnabled = false
        }
        val periodLabels = listOf("Дела", "День", "Неделя", "Месяц")
        val tabs = CommercialAgendaPeriod.values().mapIndexed { index, mode ->
            RadioButton(this).apply {
                id = View.generateViewId()
                text = periodLabels[index]
                textSize = 12f
                minHeight = dp(48)
                isSaveEnabled = false
                contentDescription = periodLabels[index]
                setOnClickListener {
                    if (!viewAdmitted()) return@setOnClickListener
                    period = mode
                    render()
                }
                modes.addView(this, RadioGroup.LayoutParams(0, -2, 1f))
            }
        }
        modes.check(tabs.first().id)
        layout.addView(modes)
        dateBar = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL; isSaveEnabled = false }
        val previous = Button(this).apply {
            text = "‹"; contentDescription = "Предыдущий период"; minHeight = dp(48)
            setOnClickListener { shiftDate(-1) }
        }
        dateLabel = label("", 14f).apply {
            gravity = android.view.Gravity.CENTER; isSaveEnabled = false
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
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
        // Preserve the original spacing across repeated bar/cutout/keyboard inset dispatches.
        val baseLeft = layout.paddingLeft
        val baseTop = layout.paddingTop
        val baseRight = layout.paddingRight
        val baseBottom = layout.paddingBottom
        ViewCompat.setOnApplyWindowInsetsListener(layout) { view, insets ->
            val safe = insets.getInsets(WindowInsetsCompat.Type.systemBars() or
                WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            view.setPadding(baseLeft + safe.left, baseTop + safe.top,
                baseRight + safe.right, baseBottom + safe.bottom)
            insets
        }
        setContentView(layout)
        ViewCompat.requestApplyInsets(layout)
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
        when (val state = display()) {
            CommercialReaderDisplay.HIDDEN -> { clearSession(); status.setText(R.string.commercial_reader_expired); return }
            CommercialReaderDisplay.NO_SNAPSHOT -> {
                hideRows(); status.setText(R.string.commercial_reader_no_snapshot); return
            }
            CommercialReaderDisplay.CURRENT, CommercialReaderDisplay.STALE ->
                updateSnapshotStatus(state, source.size)
        }
        val agenda = CommercialPublicAgenda.create(source) ?: run {
            clearSession(); status.setText(R.string.commercial_reader_failed); return
        }
        synchronizeAgendaDate()
        val selection = agenda.select(period, anchor.date)
        val rowsData = selection.rows
        modes.visibility = View.VISIBLE
        dateBar.visibility = if (period == CommercialAgendaPeriod.CASES) View.GONE else View.VISIBLE
        val dateText = CommercialPublicAgenda.periodLabel(period, anchor.date)
        if (dateLabel.text.toString() != dateText) dateLabel.text = dateText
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

    // Refresh only the freshness label; do not rebuild rows, alter selection or request data.
    private fun updateSnapshotStatus(state: CommercialReaderDisplay, count: Int) {
        val message = when (state) {
            CommercialReaderDisplay.CURRENT -> getString(R.string.commercial_reader_count, count)
            CommercialReaderDisplay.STALE -> getString(R.string.commercial_reader_stale, count)
            else -> return
        }
        // Avoid repeated accessibility-live-region announcements on unchanged ticks.
        if (status.text.toString() != message) status.text = message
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

    // Only a changed visible date range warrants a new render or accessibility announcement.
    private fun synchronizeAgendaDate(): Boolean {
        val next = anchor.refreshed(Instant.now())
        if (next == anchor) return false
        val previousDate = anchor.date
        anchor = next
        return CommercialPublicAgenda.periodLabel(period, previousDate) !=
            CommercialPublicAgenda.periodLabel(period, anchor.date)
    }

    private fun viewAdmitted(): Boolean =
        resumed && allowed && result?.snapshot != null && display() != CommercialReaderDisplay.HIDDEN

    private fun shiftDate(delta: Long) {
        if (!viewAdmitted()) return
        anchor = anchor.shifted(period, delta, Instant.now())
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
        anchor = CommercialAgendaAnchor.current(Instant.now())
        modes.check(modes.getChildAt(0).id)
        input.text.clear()
        setButtons(false)
    }

    private fun setButtons(busy: Boolean) {
        val codeVisibility = if (grant == null) View.VISIBLE else View.GONE
        inputLabel.visibility = codeVisibility
        input.visibility = codeVisibility
        submit.visibility = codeVisibility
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
