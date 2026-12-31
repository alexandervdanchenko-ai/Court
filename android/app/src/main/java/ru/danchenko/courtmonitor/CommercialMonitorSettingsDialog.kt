package ru.danchenko.courtmonitor

import android.app.Activity
import android.app.AlertDialog
import android.content.Context
import android.text.InputFilter
import android.text.InputType
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import ru.danchenko.courtmonitor.core.CommercialMonitorIntervalPreference

/** Actual local preference UI. Saves an interval only, never enabled/consent,
 * scope, case selection, job ticket or account information. No scheduler call.
 */
internal object CommercialMonitorSettingsDialog {
    private const val PREFS = "commercial_monitor_interval_preference_v1"
    private const val INTERVAL = "desired_minutes"

    fun show(activity: Activity): AlertDialog {
        val prefs = activity.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val prior = try { prefs.getInt(INTERVAL, -1) } catch (_: ClassCastException) { -1 }
        val dp = activity.resources.displayMetrics.density
        val content = LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            val pad = (20 * dp).toInt()
            setPadding(pad,pad,pad,pad)
        }
        content.addView(TextView(activity).apply {
            setText(R.string.commercial_monitor_unavailable)
            textSize = 15f
        })
        val input = EditText(activity).apply {
            hint = activity.getString(R.string.commercial_monitor_interval)
            inputType = InputType.TYPE_CLASS_NUMBER
            // Keep one excess digit visible so parse() rejects, rather than truncates, invalid paste.
            filters = arrayOf(InputFilter.LengthFilter(5))
            isSaveEnabled = false
            if (CommercialMonitorIntervalPreference.isValid(prior)) setText(prior.toString())
        }
        content.addView(input)
        val scroll = ScrollView(activity).apply { addView(content) }
        val dialog = AlertDialog.Builder(activity)
            .setTitle(R.string.commercial_monitor_settings)
            .setView(scroll)
            .setPositiveButton(R.string.commercial_monitor_save, null)
            .setNegativeButton(R.string.cancel, null)
            .setNeutralButton(R.string.commercial_monitor_clear, null)
            .create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val value = CommercialMonitorIntervalPreference.parse(input.text.toString())
                if (value == null) {
                    input.error = activity.getString(R.string.commercial_monitor_invalid)
                    return@setOnClickListener
                }
                finishEdit(activity, dialog, try { prefs.edit().putInt(INTERVAL,value).commit() }
                    catch (_:Exception) { false }, R.string.commercial_monitor_saved)
            }
            dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
                finishEdit(activity,dialog,try { prefs.edit().remove(INTERVAL).commit() }
                    catch (_:Exception) { false },R.string.commercial_monitor_cleared)
            }
        }
        dialog.show()
        return dialog
    }

    private fun finishEdit(activity: Activity, dialog: AlertDialog, saved: Boolean, success: Int) {
        Toast.makeText(activity,if(saved)success else R.string.commercial_monitor_save_error,Toast.LENGTH_SHORT).show()
        if(saved)dialog.dismiss()
    }
}
