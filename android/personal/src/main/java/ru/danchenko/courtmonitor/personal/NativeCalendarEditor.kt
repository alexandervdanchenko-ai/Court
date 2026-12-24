package ru.danchenko.courtmonitor.personal

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.provider.CalendarContract
import android.provider.CalendarContract.Events
import ru.danchenko.courtmonitor.core.NativeCalendarDraft

/** ACTION_INSERT is an editor handoff, not a calendar provider write. No calendar permissions. */
internal object NativeCalendarEditor {
    fun intent(draft:NativeCalendarDraft):Intent=Intent(Intent.ACTION_INSERT,Events.CONTENT_URI).apply {
        putExtra(Events.TITLE,draft.title)
        putExtra(CalendarContract.EXTRA_EVENT_BEGIN_TIME,draft.beginMillis)
        putExtra(CalendarContract.EXTRA_EVENT_ALL_DAY,draft.allDay)
        putExtra(Events.EVENT_TIMEZONE,draft.zoneId)
        draft.endMillis?.let{putExtra(CalendarContract.EXTRA_EVENT_END_TIME,it);putExtra(Events.EVENT_END_TIMEZONE,draft.zoneId)}
        draft.location?.let{putExtra(Events.EVENT_LOCATION,it)}
        draft.description?.let{putExtra(Events.DESCRIPTION,it)}
    }

    /** The user sees the exact outbound fields and confirms again before opening another app. */
    fun confirm(activity:Activity,draft:NativeCalendarDraft,notice:String,allowed:()->Boolean,
                revalidate:((()->Unit)->Unit)?=null,failed:()->Unit):AlertDialog {
        val warning="Откроется редактор календаря телефона. Само событие не сохраняется автоматически. Выбранный календарь может синхронизировать эти поля с облаком. Проверьте дату, время и календарь перед сохранением."
        return AlertDialog.Builder(activity).setTitle("Передать в календарь телефона?")
            .setMessage(listOf(draft.preview,notice,warning).filter{it.isNotBlank()}.joinToString("\n\n"))
            .setNegativeButton("Отмена",null)
            .setPositiveButton("Открыть редактор"){_,_->
                if(!allowed() || activity.isFinishing || activity.isDestroyed){failed();return@setPositiveButton}
                val open:()->Unit={
                    if(!allowed() || activity.isFinishing || activity.isDestroyed)failed()
                    else try{activity.startActivity(intent(draft))}catch(_:Exception){failed()}
                }
                // Local mutable sources re-read on the worker after confirmation;
                // only the foreground callback may open the editor.
                if(revalidate!=null)revalidate(open) else open()
            }.create()
    }
}
