package ru.danchenko.courtmonitor.personal

import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PersonalActivityInstrumentedTest {
    private fun texts(v:View):List<String> =
        (if(v is TextView)listOf(v.text.toString()) else emptyList())+
        (if(v is ViewGroup)(0 until v.childCount).flatMap{index->texts(v.getChildAt(index))} else emptyList())

    @Test fun defaultBuildDoesNotOfferPaymentOrShowUnverifiedData() {
        assertTrue(BuildConfig.PERSONAL_ORIGIN.isEmpty())
        ActivityScenario.launch(PersonalActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                assertTrue((activity.window.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE) != 0)
                val labels=texts(activity.window.decorView)
                assertTrue(labels.any{it.contains("CourtMonitor")})
                assertTrue(labels.any{it.contains("Адрес сервера не настроен") || it.contains("Подтверждённого доступа нет")})
                assertFalse(labels.any{it.contains("Оплатить") || it.contains("Продлить")})
            }
        }
    }
}
