package ru.danchenko.courtmonitor.personal

import android.app.Activity
import android.app.AlertDialog
import android.graphics.Typeface
import android.text.InputType
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.ArrayAdapter
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ScrollView
import android.widget.Spinner
import android.widget.TextView
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.Executor
import ru.danchenko.courtmonitor.core.EncryptedPersonalCalendarStore
import ru.danchenko.courtmonitor.core.PersonalCalendarConflict
import ru.danchenko.courtmonitor.core.PersonalCalendarEditor
import ru.danchenko.courtmonitor.core.PersonalCalendarItem
import ru.danchenko.courtmonitor.core.PersonalCalendarRecord
import ru.danchenko.courtmonitor.core.PersonalCalendarState
import ru.danchenko.courtmonitor.core.PersonalReaderCase
import ru.danchenko.courtmonitor.core.NativeCalendarHandoff
import ru.danchenko.courtmonitor.core.PersonalCaseDetailPresentation

internal data class CalendarImportedView(val rows:List<PersonalReaderCase>,val notice:String)

/**
 * Standalone native calendar panel. Host owns the Activity lifecycle and the
 * serial disk executor. Call open() on entering the tab, close() before pause,
 * removal, account/profile switch or destruction; no polling or scheduler here.
 * imported() returns one authorization-checked projection and freshness notice.
 */
internal class PersonalCalendarPanel(
    private val activity:Activity,
    private val worker:Executor,
    private val store:()->EncryptedPersonalCalendarStore,
    private val active:()->Boolean,
    private val imported:()->CalendarImportedView = {CalendarImportedView(emptyList(),"Нет доступного снимка судебных заседаний.")},
    private val openImported:(PersonalReaderCase)->Unit={},
    private val loadLocal:()->List<ru.danchenko.courtmonitor.core.IndependentCalendarEntry> = {emptyList()},
) {
    private val ui=CourtUi(activity)
    private val zone=ZoneId.of("Europe/Moscow")
    private val clock=DateTimeFormatter.ofPattern("HH:mm").withZone(zone)
    val root=vertical().apply{setBackgroundColor(ui.canvas)}
    private var mode=AgendaMode.WEEK
    private var anchor=today()
    private var state:PersonalCalendarState?=null
    private var status=""
    private var dialog:AlertDialog?=null
    private var deletion:AlertDialog?=null
    private var calendarConfirmation:AlertDialog?=null
    private var gridExpanded=false
    private var archiveExpanded=false
    private var importedRows:List<PersonalReaderCase> = emptyList()
    private var localEntries:List<ru.danchenko.courtmonitor.core.IndependentCalendarEntry> = emptyList()
    private var localNotice=""
    private var importedLabel=""
    private var shownList:ListView?=null
    @Volatile private var generation=0L
    @Volatile private var opened=false
    private var busy=false

    private fun today()=Instant.now().atZone(zone).toLocalDate()
    private fun dp(value:Int)=ui.dp(value)
    private fun vertical()=LinearLayout(activity).apply{orientation=LinearLayout.VERTICAL}
    private fun horizontal()=LinearLayout(activity).apply{orientation=LinearLayout.HORIZONTAL}
    private fun text(value:String,size:Float=15f,bold:Boolean=false,color:Int=ui.ink)=TextView(activity).apply {
        text=value;textSize=size;setTextColor(color)
        typeface=ui.font(bold)
        setPadding(dp(12),dp(8),dp(12),dp(8))
    }
    private fun button(value:String,role:CourtUi.Action=CourtUi.Action.SECONDARY,run:()->Unit)=Button(activity).apply{
        text=value;ui.style(this,role);setOnClickListener{if(opened&&active())run()}
    }
    private fun LinearLayout.fill(btn:Button){addView(btn,LinearLayout.LayoutParams(0,-2,1f))}
    private fun current(token:Long)=opened && generation==token && active()
    private fun labelDraft(item:PersonalCalendarItem):String {
        val d=requireNotNull(item.record.draft)
        val time=if(item.start==null||item.end==null)"" else clock.format(item.start)+" - "+clock.format(item.end)
        val first=item.first;val last=item.last
        val interval=when {
            first==null -> "Без даты"
            last!=null&&last!=first -> CalendarAgenda.dateLabel(first)+" - "+CalendarAgenda.dateLabel(last)
            else -> CalendarAgenda.dateLabel(first)
        }
        val type=when(d.kind){"task"->"Задача";"meeting"->"Встреча";else->"Заметка"}
        val marker=if(item.id.endsWith(":due"))"Срок задачи" else type
        return listOf(marker+" · "+d.title,listOf(interval,time).filter{it.isNotBlank()}.joinToString(" · "),
            when(d.status){"completed"->"Выполнено";"cancelled"->"Отменено";else->""},
            d.due?.let{"Срок: "+CalendarAgenda.dateLabel(LocalDate.parse(it))}.orEmpty(),
            d.location).filter{it.isNotBlank()}.joinToString("\n")
    }

    /** Re-entering reloads only when explicitly requested by host. */
    fun open(){
        if(!active())return
        opened=true;generation++;busy=false;state=null;status="";localEntries=emptyList();localNotice="";reload()
    }
    /** Host invokes immediately after imported authorization/snapshot changes. */
    fun refreshHearings(){
        if(opened&&active()){
            val fresh=imported()
            if(fresh.rows!=importedRows || fresh.notice!=importedLabel)render(preserveScroll=true)
        }
    }
    fun close(){
        opened=false;generation++;busy=false;deletion?.dismiss();deletion=null;calendarConfirmation?.dismiss();calendarConfirmation=null;dialog?.dismiss();dialog=null
        state=null;status="";importedRows=emptyList();importedLabel="";localEntries=emptyList();localNotice="";shownList=null;root.removeAllViews()
    }

    private fun reload(){
        val token=generation
        busy=true;status="Загрузка локального календаря";render()
        try {
            worker.execute{
                if(!opened || generation!=token)return@execute
                val result=runCatching{store().load()}
                val localResult=runCatching{loadLocal()}
                activity.runOnUiThread{
                    if(!current(token))return@runOnUiThread
                    busy=false
                    result.onSuccess{state=it;status=""}
                    result.onFailure{state=null;status="Не удалось прочитать локальный календарь. Данные не заменены."}
                    localResult.onSuccess{localEntries=it;localNotice="Проверено телефоном: "+it.size}
                    localResult.onFailure{localEntries=emptyList();localNotice="Локальные результаты проверки недоступны; данные не удалены."}
                    render()
                }
            }
        }catch(_:Exception){busy=false;status="Локальное хранилище недоступно.";render()}
    }

    private data class Row(val text:String,val heading:Boolean=false,val record:PersonalCalendarRecord?=null,val importedCase:PersonalReaderCase?=null,
        val localEntry:ru.danchenko.courtmonitor.core.IndependentCalendarEntry?=null)
    /** Worker-owned disk check at the explicit native-editor confirmation.
     * Never open a previous draft after a close/pause or a failed read. */
    private fun revalidateHandoff(check:()->Boolean,stale:()->Unit,openEditor:()->Unit){
        if(!opened||!active()||busy)return
        val token=generation;busy=true
        try{
            worker.execute{
                if(!opened||generation!=token)return@execute
                val verified=runCatching(check).getOrDefault(false)
                activity.runOnUiThread{
                    if(!current(token))return@runOnUiThread
                    busy=false
                    if(verified)openEditor() else stale()
                }
            }
        }catch(_:Exception){busy=false;stale()}
    }
    private fun showLocalHearing(entry:ru.danchenko.courtmonitor.core.IndependentCalendarEntry){
        if(!opened||!active()||!localEntries.contains(entry))return
        dialog?.dismiss()
        val checked=Instant.ofEpochSecond(entry.checkedAt).atZone(zone).format(DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm"))
        val attemptNotice=if(entry.latestAttemptVerified)"" else if(entry.pendingClaimStartedAt!=null){
            val stamp=Instant.ofEpochSecond(requireNotNull(entry.pendingClaimStartedAt)).atZone(zone).format(DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm"))
            " Проверка, начатая $stamp (МСК), ещё не завершена. Перед передачей в календарь дождитесь подтверждённого результата."
        }else{
            val stamp=Instant.ofEpochSecond(entry.lastAttempt).atZone(zone).format(DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm"))
            " Последняя попытка $stamp (МСК) не подтвердила новые сведения. Перед передачей в календарь обновите проверку."
        }
        val outbound=NativeCalendarHandoff.publicHearing(entry.case).takeIf{entry.latestAttemptVerified}
        val exportAllowed={opened&&active()&&localEntries.contains(entry)}
        val calendarExport:(()->Unit)?=if(outbound!=null){{
            if(exportAllowed()){
                dialog?.dismiss()
                val confirm=NativeCalendarEditor.confirm(activity,outbound,
                    "Последняя подтверждённая проверка телефона: $checked (московское время).",exportAllowed,
                    revalidate={openEditor->revalidateHandoff({NativeCalendarHandoff.currentIndependent(entry,loadLocal())},{
                        localEntries=emptyList();localNotice="Сохранённые результаты изменились или недоступны. Обновите календарь."
                        status="Передача отменена: подтвердите актуальное заседание заново.";render(preserveScroll=true)
                    },openEditor)}){
                    status="Редактор календаря недоступен или сведения изменились.";render(preserveScroll=true)
                }
                dialog=confirm;confirm.setOnDismissListener{if(dialog===confirm)dialog=null}
                confirm.show();confirm.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            }
        }}else null
        val modal=PersonalPublicDetailView.create(activity,entry.case,
            "Последние подтверждённые сведения телефона: $checked (московское время проверки). Не зависит от доступа к ПК.$attemptNotice",
            allowed={opened&&active()&&localEntries.contains(entry)},
            failed={status="Официальная ссылка недоступна.";render(preserveScroll=true)},calendarExport=calendarExport)
        dialog=modal
        modal.setOnDismissListener{if(dialog===modal)dialog=null}
        modal.show();modal.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }

    private fun render(preserveScroll:Boolean=false){
        if(!opened||!active()){root.removeAllViews();return}
        val first=if(preserveScroll)shownList?.firstVisiblePosition ?: 0 else 0
        val offset=if(preserveScroll)shownList?.getChildAt(0)?.top ?: 0 else 0
        val fresh=imported();importedRows=fresh.rows;importedLabel=fresh.notice
        shownList=null;root.removeAllViews()
        val toolbar=horizontal()
        val modes=listOf(AgendaMode.DAY,AgendaMode.WEEK,AgendaMode.MONTH)
        lateinit var modeButton:Button
        modeButton=button(mode.title+" ▾"){
            ui.menu(modeButton,modes.map{CourtUi.MenuOption(it.ordinal,it.title)},mode.ordinal){id->
                if(opened&&active()){modes.firstOrNull{it.ordinal==id}?.let{mode=it;gridExpanded=false;render()}}
            }
        }.apply{contentDescription="Режим календаря: "+mode.title+". Открыть список"}
        toolbar.fill(modeButton)
        lateinit var actions:Button
        actions=button("Действия ▾"){
            ui.menu(actions,listOf(CourtUi.MenuOption(1,"Сегодня"),CourtUi.MenuOption(2,"Обновить",!busy))){id->
                if(opened&&active())when(id){1->{anchor=today();render()};2->{if(!busy)reload()}}
            }
        }.apply{contentDescription="Открыть действия календаря"}
        toolbar.fill(actions)
        toolbar.fill(button("Добавить",CourtUi.Action.PRIMARY){edit(null)}.apply{isEnabled=!busy&&state!=null})
        root.addView(toolbar)
        val nav=horizontal()
        nav.fill(button("‹"){anchor=CalendarAgenda.shift(mode,anchor,-1);render()})
        nav.addView(text(CalendarAgenda.periodLabel(mode,anchor,today()),15f,true),
            LinearLayout.LayoutParams(0,-2,3f))
        nav.fill(button("›"){anchor=CalendarAgenda.shift(mode,anchor,1);render()})
        root.addView(nav)
        if(state==null&&!busy)root.addView(button("Повторить чтение"){reload()})
        root.addView(ui.status(text(listOf(status,"Личные записи на телефоне · время по Москве")
            .filter{it.isNotBlank()}.joinToString("\n"),13f,color=ui.muted)))
        val rows=mutableListOf<Row>()
        val gridHolder=vertical()
        val cutoff=today().minusDays(30)
        // Suppress only an identical official case and fully matching typed hearing;
        // unknown or conflicting appointments remain separately source-labelled.
        val localVisible=localEntries.filter{entry->!entry.latestAttemptVerified || importedRows.none{pc->
            ru.danchenko.courtmonitor.core.IndependentCalendarProjection.sameConfirmedHearing(pc,entry.case)
        }}
        val judicial=AgendaIndex(importedRows+localVisible.map{it.case}).select(mode,anchor,today(),"").days.filter{it.date>=cutoff}
        val snapshot=state
        if(snapshot!=null){
            val range=CalendarAgenda.range(mode,anchor,today())
            val last=requireNotNull(range.last)
            val projected=snapshot.project(range.first,last,today())
            // The compact month/week selector uses the same native cells and
            // period projection. No 24-hour grid or alarm capability implied.
            if(mode!=AgendaMode.DAY){
                root.addView(button(if(gridExpanded)"Скрыть сетку" else "Показать сетку"){gridExpanded=!gridExpanded;render()})
            }
            if(mode!=AgendaMode.DAY&&gridExpanded){
                val counts=mutableMapOf<LocalDate,Int>()
                for(item in projected.scheduled){
                    var day=maxOf(range.first,requireNotNull(item.first))
                    val end=minOf(last,requireNotNull(item.last))
                    while(day<=end){counts[day]=(counts[day]?:0)+1;day=day.plusDays(1)}
                }
                for(day in judicial)counts[day.date]=(counts[day.date]?:0)+day.entries.size
                val header=horizontal()
                listOf("Пн","Вт","Ср","Чт","Пт","Сб","Вс").forEach{title->
                    header.addView(text(title,12f,color=ui.muted).apply{gravity=android.view.Gravity.CENTER;setPadding(0,0,0,0)},
                        LinearLayout.LayoutParams(0,-2,1f))
                }
                gridHolder.minimumWidth=dp(350)
                gridHolder.addView(header)
                for(week in CalendarAgenda.cells(mode,anchor,today(),counts).chunked(7)){
                    val row=horizontal()
                    for(cell in week){
                        row.fill(button(cell.date.dayOfMonth.toString()+(if(cell.count>0)"\n"+cell.count else ""),CourtUi.Action.TAB){
                            anchor=cell.date;mode=AgendaMode.DAY;render()
                        }.apply{
                            isSelected=cell.date==anchor
                            // Keep readable contrast even for adjacent-month days.
                            alpha=1f
                            contentDescription=CalendarAgenda.dateLabel(cell.date)+", личных записей и заседаний: "+cell.count
                        })
                    }
                    gridHolder.addView(row)
                }
            }
            rows.add(Row("Личный календарь",true))
            if(projected.scheduled.isEmpty())rows.add(Row("В этом периоде пока нет записей."))
            projected.scheduled.forEach{rows.add(Row(labelDraft(it),record=it.record))}
            rows.add(Row("Просроченные задачи · "+projected.overdue.size,true))
            projected.overdue.forEach{rows.add(Row(labelDraft(it),record=it.record))}
            rows.add(Row("Без даты · "+projected.undated.size,true))
            projected.undated.forEach{rows.add(Row(labelDraft(it),record=it.record))}
            root.addView(button(if(archiveExpanded)"Скрыть архив" else "Архив личных записей"){archiveExpanded=!archiveExpanded;render()})
            if(archiveExpanded){
                val archived=snapshot.records.filter{it.draft?.status in setOf("completed","cancelled")}
                    .sortedByDescending{it.updatedAt}
                rows.add(Row("Выполнено и отменено · "+archived.size,true))
                archived.forEach{r->
                    val d=requireNotNull(r.draft)
                    rows.add(Row(listOf(d.title,if(d.status=="completed")"Выполнено" else "Отменено",
                        d.day?:d.start?:d.due.orEmpty()).filter{it.isNotBlank()}.joinToString("\n"),record=r))
                }
            }
            // Show completed or cancelled records in their original periods;
            // personal notes/events are not automatically purged after 30 days.
        } else if(!busy) rows.add(Row("Календарь недоступен."))
        rows.add(Row("Судебные заседания · только чтение",true))
        rows.add(Row(listOf(importedLabel,localNotice,"Время заседания как указано судом; часовой пояс не передан.").filter{it.isNotBlank()}.joinToString("\n")))
        if(judicial.isEmpty())rows.add(Row("В выбранном периоде нет доступных подтверждённых заседаний."))
        judicial.forEach{day->
            rows.add(Row(CalendarAgenda.dateLabel(day.date),true))
            day.entries.forEach{e->
                val local=localVisible.firstOrNull{it.case==e.case}
                rows.add(Row(listOf(PersonalCaseDetailPresentation.hearingTypeLabel(e.case.details),e.slot.timeLabel(),"№ "+e.case.number,e.case.courtName,
                    PersonalCaseDetailPresentation.hearingRoomLabel(e.case.details).orEmpty(),
                    if(local!=null)when{local.latestAttemptVerified->"Телефон · последняя проверка";local.pendingClaimStartedAt!=null->"Телефон · проверка не завершена";else->"Телефон · последняя попытка не подтвердила сведения"} else "ПК · снимок")
                    .filter{it.isNotBlank()}.joinToString("\n"),importedCase=if(local==null)e.case else null,localEntry=local))
            }
        }
        val list=ListView(activity).apply{
            setBackgroundColor(ui.surface)
            divider=android.graphics.drawable.ColorDrawable(ui.line);dividerHeight=dp(1)
            if(gridHolder.childCount>0)addHeaderView(android.widget.HorizontalScrollView(activity).apply{
                isFillViewport=true;addView(gridHolder,android.widget.FrameLayout.LayoutParams(-2,-2))
            },null,false)
            adapter=object:BaseAdapter(){
                override fun getCount()=rows.size
                override fun getItem(position:Int)=rows[position]
                override fun getItemId(position:Int)=position.toLong()
                override fun isEnabled(position:Int)=!busy&&(rows[position].record!=null || rows[position].importedCase!=null || rows[position].localEntry!=null)
                override fun getView(position:Int,convertView:View?,parent:ViewGroup?):View{
                    val r=rows[position]
                    return (convertView as? TextView ?: text("")).apply{
                        text=r.text;textSize=if(r.heading)13f else 15f
                        typeface=ui.font(r.heading)
                        minimumHeight=if(r.record!=null || r.importedCase!=null || r.localEntry!=null)dp(48) else 0
                        setTextColor(when{r.heading->ui.muted;r.text.startsWith("Срок задачи")->ui.warning;else->ui.ink})
                        setBackgroundColor(if(r.heading)ui.raised else ui.surface)
                    }
                }
            }
            setOnItemClickListener{_,_,position,_->if(!busy&&opened&&active()){
                val row=getItemAtPosition(position) as? Row
                row?.record?.let(::edit) ?: row?.localEntry?.let(::showLocalHearing) ?: row?.importedCase?.let(openImported)
            }}
        }
        shownList=list
        root.addView(list,LinearLayout.LayoutParams(-1,0,1f))
        if(preserveScroll)list.setSelectionFromTop(first.coerceAtMost(maxOf(0,list.count-1)),offset)
    }

    /** Called only by UI; no data text is logged or sent externally. */
    private fun edit(record:PersonalCalendarRecord?){
        if(!opened||!active()||busy)return
        dialog?.dismiss()
        val editor=record?.draft?.let{PersonalCalendarEditor.from(it)}?:PersonalCalendarEditor.create(anchor)
        val form=vertical().apply{setPadding(dp(16),dp(8),dp(16),dp(8))}
        fun field(label:String,value:String,multiline:Boolean=false):EditText{
            form.addView(text(label,13f,color=ui.muted))
            return EditText(activity).apply{
                ui.field(this);setText(value)
                isSaveEnabled=false;importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
                inputType=InputType.TYPE_CLASS_TEXT or if(multiline)InputType.TYPE_TEXT_FLAG_MULTI_LINE else 0
                imeOptions=imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
                setSingleLine(!multiline);if(multiline)minLines=3
                form.addView(this,LinearLayout.LayoutParams(-1,-2))
            }
        }
        fun choice(label:String,values:List<Pair<String,String>>,current:String):Spinner{
            form.addView(text(label,13f,color=ui.muted))
            return Spinner(activity).apply{
                adapter=ArrayAdapter(activity,android.R.layout.simple_spinner_dropdown_item,values.map{it.second})
                setSelection(values.indexOfFirst{it.first==current}.coerceAtLeast(0))
                form.addView(this,LinearLayout.LayoutParams(-1,dp(48)))
            }
        }
        val kinds=listOf("task" to "Задача","meeting" to "Встреча","note" to "Заметка")
        val timings=listOf("none" to "Без даты","day" to "Весь день","timed" to "По времени")
        val statuses=listOf("open" to "Открыто","completed" to "Выполнено","cancelled" to "Отменено")
        val kind=choice("Тип",kinds,editor.kind);val title=field("Название",editor.title)
        val timing=choice("Расписание",timings,editor.timing)
        val first=field("Дата начала (ГГГГ-ММ-ДД)",editor.day)
        val last=field("Дата окончания (необязательно)",editor.lastDay)
        val start=field("Время начала (ЧЧ:ММ)",editor.startTime)
        val end=field("Время окончания (ЧЧ:ММ)",editor.endTime)
        val tz=field("Часовой пояс (IANA)",editor.zone)
        val due=field("Срок задачи (ГГГГ-ММ-ДД)",editor.due)
        val stateChoice=choice("Статус",statuses,editor.status)
        val location=field("Место",editor.location)
        val category=field("Категория",editor.category)
        val notes=field("Заметки",editor.notes,true)
        val reminders=field("Напоминания (минуты до события, через запятую)",editor.reminders)
        form.addView(text("Пока только сохраняются настройки напоминаний; системные уведомления ещё не подключены.",13f,color=ui.muted))
        fun calendarHandoff(label:String,draft:ru.danchenko.courtmonitor.core.NativeCalendarDraft,notice:String){
            form.addView(button(label){
                val exportAllowed={opened&&active()&&!busy&&state?.records?.any{it==record}==true}
                if(exportAllowed()){
                    calendarConfirmation?.dismiss()
                    val confirm=NativeCalendarEditor.confirm(activity,draft,notice,exportAllowed,
                        revalidate={openEditor->revalidateHandoff({record!=null && NativeCalendarHandoff.currentSaved(record,store().load().records)},{
                            dialog?.dismiss();status="Передача отменена: запись изменилась или недоступна. Обновите календарь.";render(preserveScroll=true)
                        },openEditor)}){
                        status="Системный календарь недоступен или запись изменилась.";render(preserveScroll=true)
                    }
                    calendarConfirmation=confirm
                    confirm.setOnDismissListener{if(calendarConfirmation===confirm)calendarConfirmation=null}
                    confirm.show();confirm.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                }
            })
        }
        if(record!=null){
            NativeCalendarHandoff.meeting(record)?.let{appointment->calendarHandoff("Передать сохранённую встречу в календарь телефона",appointment,
                "Передаётся только сохранённая версия, не изменения редактора выше.")}
            val note=NativeCalendarHandoff.note(record)
            if(note!=null){
                calendarHandoff("Передать заметку: только название и дату/время",note,
                    "Передаётся только сохранённая версия заметки, без её текста.")
                if(record.draft?.notes?.isNotEmpty()==true)NativeCalendarHandoff.note(record,true)?.let{full->
                    calendarHandoff("Передать заметку вместе с текстом",full,
                        "Передаётся сохранённый текст, не изменения редактора выше. Текст получает другое приложение; проверьте его и настройки синхронизации календаря.")
                }
            } else if(record.draft?.kind=="note" && record.draft?.status=="open" && record.draft?.day==null && record.draft?.start==null){
                form.addView(text("Для передачи заметки в системный календарь сначала сохраните выбранную дату или время.",13f,color=ui.muted))
            }
        }
        val error=text("",13f,color=ui.danger);form.addView(error)
        val scroll=ScrollView(activity).apply{addView(form)}
        val builder=AlertDialog.Builder(activity).setTitle(if(record==null)"Новая запись" else "Редактирование")
            .setView(scroll).setNegativeButton("Отмена",null).setPositiveButton("Сохранить",null)
        if(record!=null)builder.setNeutralButton("Удалить",null)
        val editorDialog=builder.create();dialog=editorDialog
        editorDialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        editorDialog.setOnDismissListener{if(dialog===editorDialog)dialog=null}
        editorDialog.show()
        editorDialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        editorDialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener{
            if(busy||!opened||!active())return@setOnClickListener
            val draft=try {
                fun value(v:EditText)=v.text.toString()
                val timingValue=timings[timing.selectedItemPosition].first
                editor.copy(kind=kinds[kind.selectedItemPosition].first,title=value(title),notes=value(notes),
                    timing=timingValue,day=value(first),lastDay=value(last),startTime=value(start),
                    endTime=value(end),zone=value(tz),due=value(due),status=statuses[stateChoice.selectedItemPosition].first,
                    reminders=value(reminders),location=value(location),category=value(category)).draft()
            }catch(_:Exception){
                error.text="Проверьте название, тип, даты, время, статус, срок и напоминания. Неоднозначное время не сохраняется."
                return@setOnClickListener
            }
            mutate(editorDialog,error){if(record==null)it.create(draft) else it.update(record.id,record.version,draft)}
        }
        if(record!=null)editorDialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener{
            if(busy||!opened||!active())return@setOnClickListener
            val confirmation=AlertDialog.Builder(activity).setTitle("Удалить личную запись?")
                .setMessage("Содержимое будет удалено с телефона. Судебное дело не изменится.")
                .setNegativeButton("Отмена",null).setPositiveButton("Удалить"){_,_->
                    if(opened&&active())mutate(editorDialog,error){it.delete(record.id,record.version)}
                }.create()
            deletion?.dismiss();deletion=confirmation
            confirmation.setOnDismissListener{if(deletion===confirmation)deletion=null}
            confirmation.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            confirmation.show()
            confirmation.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        }
    }

    private fun mutate(editor:AlertDialog,error:TextView,action:(EncryptedPersonalCalendarStore)->Unit){
        if(busy||!opened||!active())return
        val token=generation;busy=true
        editor.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled=false
        editor.getButton(AlertDialog.BUTTON_NEUTRAL)?.isEnabled=false
        fun failed(ex:Throwable){
            busy=false;error.text=if(ex is PersonalCalendarConflict)
                "Запись изменилась. Закройте окно, нажмите «Обновить» и откройте её заново." else
                "Запись не сохранена. Проверьте поля и доступность защищённого хранилища."
            editor.getButton(AlertDialog.BUTTON_POSITIVE).isEnabled=true
            editor.getButton(AlertDialog.BUTTON_NEUTRAL)?.isEnabled=true
        }
        try {
            worker.execute{
                if(!opened||generation!=token)return@execute
                val result=runCatching{action(store())}
                activity.runOnUiThread{
                    if(!current(token))return@runOnUiThread
                    result.onSuccess{busy=false;status="";editor.dismiss();reload()}
                    result.onFailure{failed(it)}
                }
            }
        }catch(ex:Exception){failed(ex)}
    }
}
