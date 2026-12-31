package ru.danchenko.courtmonitor

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.updatePadding
import java.time.Instant
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import ru.danchenko.courtmonitor.core.ChannelException
import ru.danchenko.courtmonitor.core.CoreException
import ru.danchenko.courtmonitor.core.CommercialReaderGrant
import ru.danchenko.courtmonitor.core.IndependentPhoneStatusKind
import ru.danchenko.courtmonitor.core.IndependentPhoneStatusView
import ru.danchenko.courtmonitor.core.LicenseLockMode
import ru.danchenko.courtmonitor.core.PairInfo
import ru.danchenko.courtmonitor.core.PairingState
import ru.danchenko.courtmonitor.core.RelayActivationFlow

/** Реальный relay activation/refresh и подтверждаемый reset; QR-сканер и реестр здесь не имитируются. */
class MainActivity : Activity() {
    private val worker = Executors.newSingleThreadExecutor()
    private val mainHandler = Handler(Looper.getMainLooper())
    private val store by lazy(LazyThreadSafetyMode.NONE) { AndroidPairingStoreFactory.create(this) }
    private val flow by lazy(LazyThreadSafetyMode.NONE) { RelayActivationFlow(store) }

    private lateinit var activationGroup: LinearLayout
    private lateinit var pairedGroup: LinearLayout
    private lateinit var pairInput: EditText
    private lateinit var activateButton: Button
    private lateinit var refreshButton: Button
    private lateinit var resetButton: Button
    private lateinit var progress: ProgressBar
    private lateinit var status: TextView
    // Separate dormant independent-phone display, never old firm/license data.
    private lateinit var independentPhoneGroup: LinearLayout
    private lateinit var independentPhoneStatus: TextView
    private var independentPhoneView: IndependentPhoneStatusView? = null
    private var independentPhoneForeground = false
    private val independentStatusTick = Runnable { renderIndependentPhoneStatus(independentPhoneView) }
    private var busy = false
    private var destroyed = false

    private var monitorSettingsDialog: AlertDialog? = null

    internal var resetDialog: AlertDialog? = null
        private set

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        buildContent()
        try {
            renderState(store.loadOrCreate())
        } catch (error: Exception) {
            showError(error)
        }
    }

    private fun buildContent() {
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(24), dp(32), dp(24), dp(32))
        }
        content.addView(text(R.string.app_name, 30f, R.color.ink).apply {
            gravity = Gravity.CENTER
            ViewCompat.setAccessibilityHeading(this, true)
        })
        content.addView(text(R.string.app_subtitle, 17f, R.color.ink_secondary).apply {
            gravity = Gravity.CENTER
            setPadding(0, dp(12), 0, dp(20))
        })

        activationGroup = LinearLayout(this).apply {
            id = R.id.activation_group
            orientation = LinearLayout.VERTICAL
        }
        activationGroup.addView(text(R.string.activation_intro, 16f, R.color.ink_secondary))
        activationGroup.addView(text(R.string.pair_code_label, 16f, R.color.ink).apply {
            id = R.id.pair_code_label
            labelFor = R.id.pair_code_input
        }, matchWrap(top = 16))
        pairInput = EditText(this).apply {
            id = R.id.pair_code_input
            hint = getString(R.string.pair_code_hint)
            textSize = 15f
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or
                InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
            isSingleLine = false
            minLines = 3
            maxLines = 6
            gravity = Gravity.TOP or Gravity.START
            importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
            isSaveEnabled = false
            setTextColor(getColor(R.color.ink))
            setHintTextColor(getColor(R.color.ink_secondary))
            setPadding(dp(12), dp(12), dp(12), dp(12))
        }
        activationGroup.addView(pairInput, matchWrap(top = 4))
        activateButton = button(R.id.activate_button, R.string.activate_relay, ::submitActivation)
        activationGroup.addView(activateButton, matchWrap(top = 12))
        content.addView(activationGroup, matchWrap())

        pairedGroup = LinearLayout(this).apply {
            id = R.id.paired_group
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        pairedGroup.addView(text(R.string.paired_title, 22f, R.color.ink).apply {
            ViewCompat.setAccessibilityHeading(this, true)
        })
        pairedGroup.addView(text(R.string.registry_not_connected, 15f, R.color.ink_secondary).apply {
            setPadding(0, dp(12), 0, dp(12))
        })
        refreshButton = button(R.id.refresh_button, R.string.refresh_access, ::refreshAccess)
        pairedGroup.addView(refreshButton, matchWrap(top = 8))
        resetButton = button(R.id.reset_button, R.string.new_pairing, ::confirmReset)
        pairedGroup.addView(resetButton, matchWrap(top = 8))
        content.addView(pairedGroup, matchWrap())

        independentPhoneGroup = LinearLayout(this).apply {
            id = R.id.independent_phone_group
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE // no independently verified phone flow wired
        }
        independentPhoneGroup.addView(text(R.string.independent_phone_title, 20f, R.color.ink).apply {
            ViewCompat.setAccessibilityHeading(this, true)
        })
        independentPhoneStatus = text(null, 16f, R.color.ink_secondary).apply {
            id = R.id.independent_phone_status
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        independentPhoneGroup.addView(independentPhoneStatus, matchWrap(top = 8))
        independentPhoneGroup.addView(text(R.string.independent_phone_manual_payment, 15f, R.color.ink_secondary),
            matchWrap(top = 6))
        content.addView(independentPhoneGroup, matchWrap(top = 16))

        // Separate account-scoped grant; never reuses or depends on old firm PairInfo.
        if (CommercialReaderGrant.available(BuildConfig.COMMERCIAL_READER_EXPERIMENTAL,
                BuildConfig.COMMERCIAL_READER_ORIGIN)) {
            content.addView(button(R.id.commercial_reader_button, R.string.commercial_reader_title) {
                if (CommercialReaderGrant.available(BuildConfig.COMMERCIAL_READER_EXPERIMENTAL,
                        BuildConfig.COMMERCIAL_READER_ORIGIN))
                    startActivity(Intent(this, CommercialReaderActivity::class.java))
            }, matchWrap(top = 16))
        }

        // Local numerical preference only; never schedules a job or grants access.
        content.addView(button(R.id.commercial_monitor_settings_button, R.string.commercial_monitor_settings) {
            if (monitorSettingsDialog?.isShowing != true) {
                monitorSettingsDialog = CommercialMonitorSettingsDialog.show(this)
            }
        }, matchWrap(top = 16))

        progress = ProgressBar(this).apply {
            id = R.id.operation_progress
            visibility = View.GONE
            contentDescription = getString(R.string.operation_running)
        }
        content.addView(progress, LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.WRAP_CONTENT,
            ViewGroup.LayoutParams.WRAP_CONTENT,
        ).apply {
            gravity = Gravity.CENTER_HORIZONTAL
            topMargin = dp(20)
        })
        status = text(null, 16f, R.color.ink_secondary).apply {
            id = R.id.operation_status
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            setPadding(0, dp(20), 0, 0)
        }
        content.addView(status, matchWrap())

        val scroll = ScrollView(this).apply {
            isFillViewport = true
            setBackgroundColor(getColor(R.color.surface))
            addView(content)
        }
        ViewCompat.setOnApplyWindowInsetsListener(scroll) { view, insets ->
            val safe = insets.getInsets(WindowInsetsCompat.Type.systemBars() or
                WindowInsetsCompat.Type.displayCutout() or WindowInsetsCompat.Type.ime())
            view.updatePadding(left = safe.left, top = safe.top, right = safe.right, bottom = safe.bottom)
            insets
        }
        setContentView(scroll)
        ViewCompat.requestApplyInsets(scroll)
    }

    private fun submitActivation() {
        if (busy) return
        val raw = pairInput.text.toString()
        if (raw.isBlank()) {
            showStatus(R.string.pair_code_required, true)
            return
        }
        val pair = try {
            PairInfo.parse(raw).forRelayActivation()
        } catch (error: CoreException) {
            showError(error)
            pairInput.text.clear()
            return
        }
        pairInput.text.clear()
        runStateTask({ flow.activate(pair) }, ::renderState)
    }

    private fun refreshAccess() {
        if (busy) return
        runStateTask(flow::refresh, ::renderState)
    }

    private fun confirmReset() {
        if (busy) return
        resetDialog = AlertDialog.Builder(this)
            .setTitle(R.string.reset_title)
            .setMessage(R.string.reset_message)
            .setNegativeButton(R.string.cancel) { dialog, _ -> dialog.dismiss() }
            .setPositiveButton(R.string.reset_confirm) { _, _ ->
                runStateTask(store::reset) { state ->
                    renderState(state)
                    showStatus(R.string.reset_complete, false)
                }
            }
            .setOnDismissListener { resetDialog = null }
            .show()
    }

    /** Один worker исключает одновременные activate/refresh/reset; сеть никогда не выполняется на UI-потоке. */
    private fun runStateTask(task: () -> PairingState, onSuccess: (PairingState) -> Unit) {
        setBusy(true)
        try {
            worker.execute {
                try {
                    val state = task()
                    mainHandler.post {
                        if (destroyed) return@post
                        setBusy(false)
                        onSuccess(state)
                    }
                } catch (error: Exception) {
                    mainHandler.post {
                        if (destroyed) return@post
                        setBusy(false)
                        showError(error)
                    }
                }
            }
        } catch (_: RejectedExecutionException) {
            if (!destroyed) {
                setBusy(false)
                showStatus(R.string.operation_failed, true)
            }
        }
    }

    private fun renderState(state: PairingState) {
        activationGroup.visibility = if (state.isPaired) View.GONE else View.VISIBLE
        pairedGroup.visibility = if (state.isPaired) View.VISIBLE else View.GONE
        if (!state.isPaired) return

        val now = Instant.now()
        val access = try {
            state.access(now)
        } catch (_: ChannelException) {
            showStatus(R.string.paired_access_refresh, true)
            return
        }
        when {
            !access.license.isLocked(now) -> showStatus(R.string.paired_access_active, false)
            access.license.lockMode == LicenseLockMode.HARD -> showStatus(R.string.paired_license_hard, true)
            else -> showStatus(R.string.paired_license_soft, true)
        }
    }

    /**
     * Display seam for the future independently verified phone flow only.
     * Null keeps the panel hidden. Never feeds activation, license, payment,
     * reader, operation availability or credentials. No caller wired today.
     */
    internal fun renderIndependentPhoneStatus(view: IndependentPhoneStatusView?) {
        mainHandler.removeCallbacks(independentStatusTick)
        val visible = view?.takeIf { independentPhoneForeground && !destroyed }
        independentPhoneView = visible
        independentPhoneGroup.visibility = if (visible == null) View.GONE else View.VISIBLE
        if (visible == null) {
            independentPhoneStatus.text = ""
            return
        }
        val now = Instant.now().epochSecond
        when (visible.kindAt(now)) {
            IndependentPhoneStatusKind.UNKNOWN -> {
                independentPhoneView = IndependentPhoneStatusView.unknown()
                independentPhoneStatus.setText(R.string.independent_phone_unknown)
            }
            IndependentPhoneStatusKind.UNKNOWN_OFFLINE ->
                independentPhoneStatus.setText(R.string.independent_phone_offline)
            IndependentPhoneStatusKind.CONFIRMED -> {
                val end = visible.accessUntil ?: return
                val formatted = android.text.format.DateFormat.getTimeFormat(this)
                    .format(java.util.Date(end * 1000L))
                independentPhoneStatus.text = getString(R.string.independent_phone_confirmed, formatted)
                // Visual expiry only; never network refresh or background access.
                mainHandler.postDelayed(independentStatusTick, (end-now).coerceIn(1L,60L)*1000L)
            }
        }
    }

    private fun setBusy(value: Boolean) {
        busy = value
        pairInput.isEnabled = !value
        activateButton.isEnabled = !value
        refreshButton.isEnabled = !value
        resetButton.isEnabled = !value
        progress.visibility = if (value) View.VISIBLE else View.GONE
        if (value) showStatus(R.string.operation_running, false)
    }

    private fun showError(error: Exception) {
        when (error) {
            is CoreException, is ChannelException -> showStatus(error.message ?: getString(R.string.operation_failed), true)
            else -> showStatus(R.string.operation_failed, true)
        }
    }

    private fun showStatus(resource: Int, isError: Boolean) = showStatus(getString(resource), isError)

    private fun showStatus(message: String, isError: Boolean) {
        status.text = message
        status.setTextColor(getColor(if (isError) R.color.error else R.color.ink_secondary))
    }

    private fun text(resource: Int?, size: Float, color: Int): TextView = TextView(this).apply {
        resource?.let(::setText)
        textSize = size
        setTextColor(getColor(color))
    }

    private fun button(id: Int, resource: Int, action: () -> Unit): Button = Button(this).apply {
        this.id = id
        setText(resource)
        minHeight = dp(48)
        setOnClickListener { action() }
    }

    private fun matchWrap(top: Int = 0): LinearLayout.LayoutParams = LinearLayout.LayoutParams(
        ViewGroup.LayoutParams.MATCH_PARENT,
        ViewGroup.LayoutParams.WRAP_CONTENT,
    ).apply { topMargin = dp(top) }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    override fun onStart() {
        super.onStart()
        independentPhoneForeground = true
    }

    override fun onStop() {
        independentPhoneForeground = false
        if (::independentPhoneGroup.isInitialized) renderIndependentPhoneStatus(null)
        super.onStop()
    }

    override fun onDestroy() {
        destroyed = true
        monitorSettingsDialog?.dismiss()
        monitorSettingsDialog = null
        resetDialog?.dismiss()
        mainHandler.removeCallbacksAndMessages(null)
        worker.shutdownNow()
        super.onDestroy()
    }
}
