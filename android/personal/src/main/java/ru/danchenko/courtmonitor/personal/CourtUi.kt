package ru.danchenko.courtmonitor.personal

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.LayerDrawable
import android.graphics.drawable.RippleDrawable
import android.graphics.drawable.StateListDrawable
import android.view.Gravity
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.PopupMenu
import android.widget.TextView

/** CourtMonitor Fluent light roles shared with desktop: neutral reading surfaces,
 * deep plum for action/focus, amber only for warnings, red only for deletion.
 * The previous graphite/burgundy palette stays selectable. */
internal class CourtUi(private val context:Context,private val appearance:CourtAppearance=CourtAppearance.read(context)) {
    enum class Action { PRIMARY, SECONDARY, DANGER, TAB }
    data class MenuOption(val id:Int,val label:String,val enabled:Boolean=true)
    val fluent:Boolean get()=appearance==CourtAppearance.FLUENT_LIGHT
    val dark:Boolean get()=appearance.isDark(context)
    private fun rgb(value:Int)=value or 0xff000000.toInt()
    private fun tone(light:Int,night:Int)=rgb(if(dark)night else light)
    private fun role(new:Int,oldLight:Int,oldDark:Int)=if(fluent)rgb(new) else tone(oldLight,oldDark)
    val graphite=rgb(0x39404B)
    val brandLine:Int get()=role(0x5B3980,0x910029,0x910029)
    val accent:Int get()=role(0x5B3980,0x910029,0xF5A5B9)
    val primary:Int get()=if(fluent)rgb(0x5B3980) else graphite
    val danger:Int get()=role(0x9D2428,0x910029,0xF5A5B9)
    val warning:Int get()=role(0xA65D08,0x875000,0xF7CE84)
    val canvas:Int get()=role(0xF6F7FA,0xECF4F7,0x181D24)
    val surface:Int get()=role(0xFFFFFF,0xFFFFFF,0x252B34)
    val raised:Int get()=role(0xF0F2F6,0xF5F9FB,0x2E3540)
    val pane:Int get()=role(0xE8EBF0,0xE1EBEF,0x333C48)
    val ink:Int get()=role(0x252A34,0x2A3039,0xF4F6F8)
    val muted:Int get()=role(0x59616E,0x5E6774,0xC0C9D4)
    val line:Int get()=role(0xD7DCE5,0xCBD6DC,0x596575)
    private val controlLine:Int get()=if(fluent)rgb(0x8992A0) else line
    private val disabledInk:Int get()=role(0x626873,0x626D79,0xBEC8D4)
    private val selectedSurface:Int get()=if(fluent)rgb(0xEFE9F6) else raised
    private val primaryPressed:Int get()=if(fluent)rgb(0x472C67) else rgb(0x262B33)
    val header:Int get()=if(fluent)surface else graphite
    val headerInk:Int get()=if(fluent)ink else Color.WHITE
    val headerBrand:Int get()=if(fluent)accent else Color.WHITE
    val headerMuted:Int get()=if(fluent)muted else rgb(0xECF4F7)

    private val regularFont by lazy{runCatching{context.resources.getFont(R.font.inter_regular)}
        .getOrElse{Typeface.create("sans-serif",Typeface.NORMAL)}}
    private val mediumFont by lazy{runCatching{context.resources.getFont(R.font.inter_medium)}
        .getOrElse{Typeface.create("sans-serif-medium",Typeface.NORMAL)}}
    private val boldFont by lazy{runCatching{context.resources.getFont(R.font.inter_semibold)}
        .getOrElse{Typeface.create("sans-serif",Typeface.BOLD)}}
    fun font(bold:Boolean=false)=if(bold)boldFont else regularFont

    /** Native focusable popup; callers keep explicit labels and stable IDs. */
    fun menu(anchor:View,options:List<MenuOption>,selected:Int?=null,choose:(Int)->Unit) {
        val popup=PopupMenu(context,anchor)
        val group=if(selected==null)0 else 1
        options.forEachIndexed{index,o->popup.menu.add(group,o.id,index,o.label).apply{isEnabled=o.enabled}}
        if(selected!=null){popup.menu.setGroupCheckable(group,true,true);popup.menu.findItem(selected)?.isChecked=true}
        popup.setOnMenuItemClickListener{item->choose(item.itemId);true}
        popup.show()
    }

    fun dp(value:Int)=(value*context.resources.displayMetrics.density+0.5f).toInt()

    private fun shape(fill:Int,stroke:Int=Color.TRANSPARENT,radius:Int=8,width:Int=1):GradientDrawable=
        GradientDrawable().apply {
            setColor(fill)
            cornerRadius=dp(radius).toFloat()
            if(stroke!=Color.TRANSPARENT)setStroke(dp(width),stroke)
        }

    private fun tabShape(selected:Boolean,focused:Boolean=false):Drawable {
        val surfaceLayer=shape(if(selected)selectedSurface else surface,if(focused)accent else Color.TRANSPARENT,0,2)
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
            val fill=if(role==Action.PRIMARY)primary else surface
            val stroke=when(role){Action.PRIMARY->primary;Action.DANGER->danger;else->controlLine}
            states.addState(intArrayOf(-android.R.attr.state_enabled),shape(pane,line))
            states.addState(intArrayOf(android.R.attr.state_focused),shape(fill,accent,width=2))
            states.addState(intArrayOf(android.R.attr.state_pressed),shape(if(role==Action.PRIMARY)primaryPressed else raised,stroke))
            states.addState(intArrayOf(),shape(fill,stroke))
        }
        // Ripple is feedback only, never changes the semantic color role.
        val ripple=if(role==Action.PRIMARY)0x28FFFFFF else if(fluent)0x205B3980 else 0x20910029
        return RippleDrawable(ColorStateList.valueOf(ripple),states,null)
    }

    fun style(button:Button,role:Action=Action.SECONDARY):Button=button.apply {
        backgroundTintList=null
        background=buttonBackground(role)
        stateListAnimator=null
        elevation=0f
        isAllCaps=false
        typeface=mediumFont
        minHeight=dp(48);minimumHeight=dp(48)
        minWidth=0;minimumWidth=0
        setPadding(dp(if(role==Action.TAB)4 else 12),dp(8),dp(if(role==Action.TAB)4 else 12),dp(8))
        if(role==Action.TAB)maxLines=2
        gravity=Gravity.CENTER
        textSize=if(role==Action.TAB)13f else 15f
        setTextColor(ColorStateList(
            arrayOf(intArrayOf(-android.R.attr.state_enabled),intArrayOf(android.R.attr.state_selected),intArrayOf()),
            intArrayOf(disabledInk,when(role){Action.PRIMARY->Color.WHITE;Action.DANGER->danger;Action.TAB->accent;else->ink},
                when(role){Action.PRIMARY->Color.WHITE;Action.DANGER->danger;Action.TAB->muted;else->ink})
        ))
    }

    fun field(input:EditText):EditText=input.apply {
        backgroundTintList=null
        background=StateListDrawable().apply {
            addState(intArrayOf(-android.R.attr.state_enabled),shape(pane,line))
            addState(intArrayOf(android.R.attr.state_focused),shape(surface,accent,width=2))
            addState(intArrayOf(),shape(surface,controlLine))
        }
        minHeight=dp(48);minimumHeight=dp(48)
        setPadding(dp(12),dp(9),dp(12),dp(9))
        textSize=15f;typeface=regularFont
        setTextColor(ink)
        setHintTextColor(muted)
    }

    fun status(text:TextView):TextView=text.apply {
        setBackgroundColor(raised)
        setTextColor(muted)
        textSize=13f;typeface=regularFont
        setPadding(dp(16),dp(10),dp(16),dp(10))
    }
}
