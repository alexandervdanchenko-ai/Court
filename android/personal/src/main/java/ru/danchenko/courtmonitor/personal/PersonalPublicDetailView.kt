package ru.danchenko.courtmonitor.personal

import android.app.AlertDialog
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.TextView
import ru.danchenko.courtmonitor.core.PersonalCaseDetailPresentation
import ru.danchenko.courtmonitor.core.PersonalDetailRow
import ru.danchenko.courtmonitor.core.PersonalReaderCase
import ru.danchenko.courtmonitor.core.PublicMonitorLink

/** The browser receives only the verified canonical public case URL, and only
 * after an explicit tap. No WebView, automatic navigation or credential extras. */
internal object PublicCaseBrowser {
    fun open(context:Context,raw:String?):Boolean {
        val safe=PublicMonitorLink.safeUrl(raw) ?:return false
        return try{
            context.startActivity(Intent(Intent.ACTION_VIEW,Uri.parse(safe)).addCategory(Intent.CATEGORY_BROWSABLE));true
        }catch(_:Exception){false}
    }
}

/** ListView virtualizes individual party rows, not a massive text block or a
 * fixed participant count. All verified names are accessible by scrolling. */
internal object PersonalPublicDetailView {
    fun create(context:Context,case:PersonalReaderCase,notice:String,allowed:()->Boolean,
               failed:()->Unit,more:(()->Unit)?=null,linkAllowed:()->Boolean=allowed,
               calendarExport:(()->Unit)?=null,independentRows:List<PersonalDetailRow> = emptyList()):AlertDialog {
        val ui=CourtUi(context)
        val slot=CalendarAgenda.slot(case)
        val rows=PersonalCaseDetailPresentation.fields(case.number,case.courtName,case.instance,
            case.nextHearing,case.details,case.publicUrl,slot?.date?.toString(),slot?.time?.toString()).toMutableList()
        if(notice.isNotBlank())rows.add(PersonalDetailRow("Источник / актуальность",notice))
        if(independentRows.isNotEmpty())rows.addAll(0,independentRows+PersonalDetailRow("Импортированные / локальные реквизиты","",true))
        val list=ListView(context).apply{
            setBackgroundColor(ui.surface);divider=android.graphics.drawable.ColorDrawable(ui.line);dividerHeight=ui.dp(1)
            adapter=object:BaseAdapter(){
                override fun getCount()=rows.size
                override fun getItem(position:Int)=rows[position]
                override fun getItemId(position:Int)=position.toLong()
                override fun isEnabled(position:Int)=false
                override fun getView(position:Int,convertView:View?,parent:ViewGroup?):View{
                    val row=convertView as? LinearLayout ?: LinearLayout(context).apply{orientation=LinearLayout.VERTICAL
                        setPadding(ui.dp(16),ui.dp(8),ui.dp(16),ui.dp(8))
                        addView(TextView(context));addView(TextView(context))}
                    val item=getItem(position)
                    row.setBackgroundColor(if(item.heading)ui.raised else ui.surface)
                    (row.getChildAt(0) as TextView).apply{text=item.label;visibility=if(item.label.isBlank())View.GONE else View.VISIBLE
                        textSize=if(item.heading)15f else 13f;typeface=ui.font(true);setTextColor(if(item.heading)ui.ink else ui.muted)}
                    (row.getChildAt(1) as TextView).apply{text=item.value;visibility=if(item.value.isBlank())View.GONE else View.VISIBLE
                        textSize=15f;typeface=ui.font();setTextColor(ui.ink);setTextIsSelectable(false)}
                    return row
                }
            }
        }
        val frame=LinearLayout(context).apply{orientation=LinearLayout.VERTICAL
            addView(list,LinearLayout.LayoutParams(-1,maxOf(ui.dp(100),minOf(ui.dp(520),(context.resources.displayMetrics.heightPixels*.62).toInt()))))
            if(calendarExport!=null)addView(Button(context).apply{
                text="В календарь телефона";ui.style(this,CourtUi.Action.SECONDARY)
                setOnClickListener{if(allowed())calendarExport() else failed()}
            },LinearLayout.LayoutParams(-1,-2))
        }
        val builder=AlertDialog.Builder(context).setTitle("Карточка дела").setView(frame)
            .setNegativeButton("Закрыть",null)
        if(more!=null)builder.setPositiveButton("Действия"){_,_->if(allowed())more()}
        val url=PublicMonitorLink.safeUrl(case.publicUrl)
        if(url!=null)builder.setNeutralButton("На сайте суда"){_,_->
            if(!linkAllowed() || !PublicCaseBrowser.open(context,url))failed()
        }
        return builder.create().apply{window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)}
    }
}
