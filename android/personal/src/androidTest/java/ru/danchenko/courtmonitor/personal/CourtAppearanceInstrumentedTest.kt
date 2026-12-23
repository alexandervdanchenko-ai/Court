package ru.danchenko.courtmonitor.personal

import android.content.Context
import android.content.res.Configuration
import android.graphics.Color
import android.os.Build
import android.view.ContextThemeWrapper
import android.view.View
import android.widget.Button
import android.widget.LinearLayout
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

/** Synthetic controls only, no Activity account, pairing, registry or networking. */
@RunWith(AndroidJUnit4::class)
class CourtAppearanceInstrumentedTest {
    @Test fun lightThemeStaysLightAndCompactActionsRemainTouchable(){
        val context=ApplicationProvider.getApplicationContext<Context>()
        val darkConf=Configuration(context.resources.configuration).apply{
            uiMode=(uiMode and Configuration.UI_MODE_NIGHT_MASK.inv()) or Configuration.UI_MODE_NIGHT_YES
            fontScale=1.3f
        }
        val changed=context.createConfigurationContext(darkConf)
        assertFalse(CourtAppearance.FLUENT_LIGHT.isDark(changed))
        assertTrue(CourtAppearance.LEGACY_SYSTEM.isDark(changed))
        InstrumentationRegistry.getInstrumentation().runOnMainSync{
            val themed=ContextThemeWrapper(changed,CourtAppearance.FLUENT_LIGHT.theme(changed))
            if(Build.VERSION.SDK_INT>=29){
                val attrs=themed.obtainStyledAttributes(intArrayOf(android.R.attr.forceDarkAllowed))
                try{assertFalse(attrs.getBoolean(0,true))}finally{attrs.recycle()}
            }
            val ui=CourtUi(themed,CourtAppearance.FLUENT_LIGHT)
            assertEquals(Color.rgb(246,247,250),ui.canvas)
            assertEquals(Color.WHITE,ui.surface)
            assertEquals(Color.rgb(91,57,128),ui.primary)
            for(width in listOf(320,390,480)){
                val row=LinearLayout(themed).apply{orientation=LinearLayout.HORIZONTAL}
                val buttons=listOf("Месяц ▾","Действия ▾","Добавить").mapIndexed{i,title->
                    Button(themed).apply{text=title;ui.style(this,if(i==2)CourtUi.Action.PRIMARY else CourtUi.Action.SECONDARY)}
                        .also{row.addView(it,LinearLayout.LayoutParams(0,-2,1f))}
                }
                row.measure(View.MeasureSpec.makeMeasureSpec(ui.dp(width),View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(0,View.MeasureSpec.UNSPECIFIED))
                row.layout(0,0,row.measuredWidth,row.measuredHeight)
                buttons.forEach{button->
                    assertTrue(button.measuredHeight>=ui.dp(48));assertTrue(button.measuredWidth>=ui.dp(48))
                    assertTrue(button.left>=0 && button.right<=row.width)
                    val layout=requireNotNull(button.layout)
                    for(line in 0 until layout.lineCount)assertEquals(0,layout.getEllipsisCount(line))
                }
            }
            val legacy=CourtUi(ContextThemeWrapper(changed,CourtAppearance.LEGACY_DARK.theme(changed)),CourtAppearance.LEGACY_DARK)
            assertTrue(legacy.dark);assertEquals(Color.rgb(24,29,36),legacy.canvas)
        }
    }
}
