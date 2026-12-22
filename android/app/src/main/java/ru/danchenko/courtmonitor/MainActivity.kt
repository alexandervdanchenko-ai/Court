package ru.danchenko.courtmonitor

import android.app.Activity
import android.os.Bundle
import android.view.Gravity
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.updatePadding

/** Первый нативный launcher: не имитирует подключение, реестр или проверку лицензии до их реализации. */
class MainActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)

        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(24), dp(40), dp(24), dp(32))
        }
        content.addView(TextView(this).apply {
            text = getString(R.string.app_name)
            textSize = 30f
            setTextColor(getColor(R.color.ink))
            gravity = Gravity.CENTER
        })
        content.addView(TextView(this).apply {
            text = getString(R.string.app_subtitle)
            textSize = 17f
            setTextColor(getColor(R.color.ink_secondary))
            gravity = Gravity.CENTER
            setPadding(0, dp(16), 0, 0)
        })
        content.addView(TextView(this).apply {
            text = getString(R.string.core_stage_status)
            textSize = 15f
            setTextColor(getColor(R.color.ink_secondary))
            gravity = Gravity.CENTER
            setPadding(0, dp(32), 0, 0)
        })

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

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()
}
