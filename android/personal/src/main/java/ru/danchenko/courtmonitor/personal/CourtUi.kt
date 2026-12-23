package ru.danchenko.courtmonitor.personal

import android.content.Context
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.LayerDrawable
import android.graphics.drawable.RippleDrawable
import android.graphics.drawable.StateListDrawable
import android.view.Gravity
import android.widget.Button
import android.widget.EditText
import android.widget.TextView

/**
 * CourtMonitor desktop "Burgundy and graphite" roles, adapted for touch.
 * Graphite primary controls, cold canvas, white reading surface; burgundy is
 * focus, selection and destructive action, not an arbitrary extra card color.
 */
internal class CourtUi(private val context: Context) {
    enum class Action { PRIMARY, SECONDARY, DANGER, TAB }
    val dark:Boolean get()=(context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK)==Configuration.UI_MODE_NIGHT_YES
    private fun rgb(value:Int)=value or 0xff000000.toInt()
    private fun tone(light:Int,night:Int)=rgb(if(dark)night else light)
    val graphite=rgb(0x39404B)
    val brandLine=rgb(0x910029)
    val accent:Int get()=tone(0x910029,0xF5A5B9)
    val canvas:Int get()=tone(0xECF4F7,0x181D24)
    val surface:Int get()=tone(0xFFFFFF,0x252B34)
    val raised:Int get()=tone(0xF5F9FB,0x2E3540)
    val pane:Int get()=tone(0xE1EBEF,0x333C48)
    val ink:Int get()=tone(0x2A3039,0xF4F6F8)
    val muted:Int get()=tone(0x5E6774,0xC0C9D4)
    val line:Int get()=tone(0xCBD6DC,0x596575)
    private val disabledInk:Int get()=tone(0x626D79,0xBEC8D4)

    fun dp(value:Int)=(value*context.resources.displayMetrics.density+0.5f).toInt()

    private fun shape(fill:Int,stroke:Int=Color.TRANSPARENT,radius:Int=8,width:Int=1):GradientDrawable=
        GradientDrawable().apply {
            setColor(fill)
            cornerRadius=dp(radius).toFloat()
            if(stroke!=Color.TRANSPARENT)setStroke(dp(width),stroke)
        }

    private fun tabShape(selected:Boolean,focused:Boolean=false):Drawable {
        val surfaceLayer=shape(if(selected)raised else surface,if(focused)accent else Color.TRANSPARENT,0,2)
        val indicator=shape(if(selected)brandLine else line,radius=0)
        return LayerDrawable(arrayOf(surfaceLayer,indicator)).apply {
            setLayerHeight(1,dp(if(selected)3 else 1))
            setLayerGravity(1,Gravity.BOTTOM)
        }
    }

    private fun buttonBackground(role:Action):Drawable {
        val states=StateListDrawable()
        if(role==Action.TAB) {
            states.addState(intArrayOf(-android.R.attr.state_enabled),tabShape(false))
            states.addState(intArrayOf(android.R.attr.state_selected,android.R.attr.state_focused),tabShape(true,true))
            states.addState(intArrayOf(android.R.attr.state_focused),tabShape(false,true))
            states.addState(intArrayOf(android.R.attr.state_selected),tabShape(true))
            states.addState(intArrayOf(),tabShape(false))
        }else {
            val fill=if(role==Action.PRIMARY)graphite else surface
            val stroke=when(role){Action.PRIMARY->graphite;Action.DANGER->accent;else->line}
            states.addState(intArrayOf(-android.R.attr.state_enabled),shape(pane,line))
            states.addState(intArrayOf(android.R.attr.state_focused),shape(fill,accent,width=2))
            states.addState(intArrayOf(android.R.attr.state_pressed),shape(if(role==Action.PRIMARY)rgb(0x262B33) else raised,stroke))
            states.addState(intArrayOf(),shape(fill,stroke))
        }
        // Ripple is feedback only, never changes the semantic color role.
        val ripple=if(role==Action.PRIMARY)0x28FFFFFF else 0x20910029
        return RippleDrawable(ColorStateList.valueOf(ripple),states,null)
    }

    fun style(button:Button,role:Action=Action.SECONDARY):Button=button.apply {
        backgroundTintList=null
        background=buttonBackground(role)
        stateListAnimator=null
        elevation=0f
        isAllCaps=false
        minHeight=dp(48);minimumHeight=dp(48)
        minWidth=0;minimumWidth=0
        setPadding(dp(if(role==Action.TAB)4 else 12),dp(8),dp(if(role==Action.TAB)4 else 12),dp(8))
        if(role==Action.TAB)maxLines=2
        gravity=Gravity.CENTER
        textSize=if(role==Action.TAB)13f else 15f
        setTextColor(ColorStateList(
            arrayOf(intArrayOf(-android.R.attr.state_enabled),intArrayOf(android.R.attr.state_selected),intArrayOf()),
            intArrayOf(disabledInk,if(role==Action.TAB)ink else if(role==Action.PRIMARY)Color.WHITE else accent,
                when(role){Action.PRIMARY->Color.WHITE;Action.DANGER->accent;Action.TAB->muted;else->ink})
        ))
    }

    fun field(input:EditText):EditText=input.apply {
        backgroundTintList=null
        background=StateListDrawable().apply {
            addState(intArrayOf(-android.R.attr.state_enabled),shape(pane,line))
            addState(intArrayOf(android.R.attr.state_focused),shape(surface,accent,width=2))
            addState(intArrayOf(),shape(surface,line))
        }
        minHeight=dp(48);minimumHeight=dp(48)
        setPadding(dp(12),dp(9),dp(12),dp(9))
        textSize=15f
        setTextColor(ink)
        setHintTextColor(muted)
    }

    fun status(text:TextView):TextView=text.apply {
        setBackgroundColor(raised)
        setTextColor(muted)
        textSize=13f
        setPadding(dp(16),dp(10),dp(16),dp(10))
    }
}
