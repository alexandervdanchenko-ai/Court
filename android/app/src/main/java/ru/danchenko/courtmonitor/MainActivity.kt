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
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException
import ru.danchenko.courtmonitor.core.ChannelException
import ru.danchenko.courtmonitor.core.CoreException
import ru.danchenko.courtmonitor.core.CommercialEntitlementStatus
import ru.danchenko.courtmonitor.core.CommercialEntitlementSummary
import ru.danchenko.courtmonitor.core.CommercialReaderGrant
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
    private lateinit var accessSummary: TextView
    private lateinit var paidUntil: TextView
    private var renderedPairing: PairingState? = null
    private val paidDate = DateTimeFormatter.ofPattern("dd.MM.uuuu HH:mm:ss 'UTC'", Locale.ROOT)
        .withZone(ZoneOffset.UTC)
    private val entitlementTick = object : Runnable {
        override fun run() {
            if (destroyed) return
            updateEntitlement()
            mainHandler.postDelayed(this, 30_000L)
        }
    }
    private var busy = false
    private var destroyed = false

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
        activationGroup.addView(pairInput, matchWrap(top = 16))
        activateButton = button(R.id.activate_button, R.string.activate_relay, ::submitActivation)
        activationGroup.addView(activateButton, matchWrap(top = 12))
        content.addView(activationGroup, matchWrap())

        pairedGroup = LinearLayout(this).apply {
            id = R.id.paired_group
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
        }
        pairedGroup.addView(text(R.string.paired_title, 22f, R.color.ink))
        accessSummary = text(null, 16f, R.color.ink).apply {
            id = R.id.access_summary
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        pairedGroup.addView(accessSummary, matchWrap(top = 12))
        paidUntil = text(null, 15f, R.color.ink_secondary).apply {
            id = R.id.access_paid_until
            visibility = View.GONE
        }
        pairedGroup.addView(paidUntil, matchWrap(top = 4))
        pairedGroup.addView(text(R.string.registry_not_connected, 15f, R.color.ink_secondary).apply {
            setPadding(0, dp(12), 0, dp(12))
        })
        refreshButton = button(R.id.refresh_button, R.string.refresh_access, ::refreshAccess)
        pairedGroup.addView(refreshButton, matchWrap(top = 8))
        resetButton = button(R.id.reset_button, R.string.new_pairing, ::confirmReset)
        pairedGroup.addView(resetButton, matchWrap(top = 8))
        content.addView(pairedGroup, matchWrap())

        // Separate account-scoped grant; never reuses or depends on old firm PairInfo.
        if (CommercialReaderGrant.available(BuildConfig.COMMERCIAL_READER_EXPERIMENTAL,
                BuildConfig.COMMERCIAL_READER_ORIGIN)) {
            content.addView(button(R.id.commercial_reader_button, R.string.commercial_reader_title) {
                if (CommercialReaderGrant.available(BuildConfig.COMMERCIAL_READER_EXPERIMENTAL,
                        BuildConfig.COMMERCIAL_READER_ORIGIN))
                    startActivity(Intent(this, CommercialReaderActivity::class.java))
            }, matchWrap(top = 16))
        }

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
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars())
            view.updatePadding(left = bars.left, top = bars.top, right = bars.right, bottom = bars.bottom)
            insets
        }
        setContentView(scroll)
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
                        updateEntitlement()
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
        renderedPairing = state
        activationGroup.visibility = if (state.isPaired) View.GONE else View.VISIBLE
        pairedGroup.visibility = if (state.isPaired) View.VISIBLE else View.GONE
        status.text = ""
        updateEntitlement()
    }

    /** Local reevaluation cannot refresh, grant or persist access. Network failure stays in the operation banner. */
    private fun updateEntitlement() {
        val summary = CommercialEntitlementSummary.from(renderedPairing, Instant.now())
        val (message, isError) = when (summary.status) {
            CommercialEntitlementStatus.UNPAIRED -> R.string.paired_access_refresh to true
            CommercialEntitlementStatus.REFRESH_REQUIRED -> R.string.paired_access_refresh to true
            CommercialEntitlementStatus.ACTIVE -> R.string.paired_access_active to false
            CommercialEntitlementStatus.GRACE -> R.string.paired_access_grace to true
            CommercialEntitlementStatus.VIEW_ONLY -> R.string.paired_license_soft to true
            CommercialEntitlementStatus.LOCKED -> R.string.paired_license_hard to true
        }
        val text = getString(message)
        if (accessSummary.text.toString() != text) accessSummary.text = text
        accessSummary.setTextColor(getColor(if (isError) R.color.error else R.color.ink_secondary))
        paidUntil.text = summary.paidUntil?.let { getString(R.string.paired_access_until, paidDate.format(it)) }.orEmpty()
        paidUntil.visibility = if (summary.paidUntil == null) View.GONE else View.VISIBLE
    }

    override fun onResume() {
        super.onResume()
        mainHandler.removeCallbacks(entitlementTick)
        entitlementTick.run()
    }

    override fun onPause() {
        mainHandler.removeCallbacks(entitlementTick)
        super.onPause()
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

    override fun onDestroy() {
        destroyed = true
        renderedPairing = null
        resetDialog?.dismiss()
        mainHandler.removeCallbacksAndMessages(null)
        worker.shutdownNow()
        super.onDestroy()
    }
}
