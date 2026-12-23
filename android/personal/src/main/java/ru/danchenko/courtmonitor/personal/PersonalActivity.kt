package ru.danchenko.courtmonitor.personal

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.content.res.Configuration
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.widget.BaseAdapter
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ListView
import android.widget.ScrollView
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.concurrent.Executors
import ru.danchenko.courtmonitor.core.EncryptedPersonalReaderStore
import ru.danchenko.courtmonitor.core.PersonalReadException
import ru.danchenko.courtmonitor.core.PersonalReadKind
import ru.danchenko.courtmonitor.core.PersonalReaderAccess
import ru.danchenko.courtmonitor.core.PersonalReaderCase
import ru.danchenko.courtmonitor.core.PersonalReaderDisplayPolicy
import ru.danchenko.courtmonitor.core.PersonalReaderPair
import ru.danchenko.courtmonitor.core.PersonalReaderProtocol
import ru.danchenko.courtmonitor.core.PersonalReaderRecord
import ru.danchenko.courtmonitor.core.PersonalReaderResult
import ru.danchenko.courtmonitor.core.PersonalReaderSnapshot

/** Independent commercial native UI. No legacy activation, writes, payments or remote commands. */
class PersonalActivity:Activity() {
    private val worker=Executors.newSingleThreadExecutor()
    private val main=Handler(Looper.getMainLooper())
    private val gate=Any()
    private var active=false
    private var epoch=0L
    private var savedStore:EncryptedPersonalReaderStore?=null // accessed only on worker
    private var snapshot:PersonalReaderSnapshot?=null
    private var access:PersonalReaderAccess?=null
    private var paired=false
    private var loading=false
    private var message:String?=null
    private var tab=0
    private var query=""
    private var calendarMode=AgendaMode.WEEK
    private var calendarAnchor:LocalDate?=null
    private var codeInput:EditText?=null
    private var detail:AlertDialog?=null
    private var pairingDialog:AlertDialog?=null
    private var localOnly=false
    private var scannerOpen=false
    private var pendingQr:String?=null
    private var pendingScanNotice:String?=null
    private val refreshTimer=Runnable { if(isActive()) refresh() }
    private val moscow=ZoneId.of("Europe/Moscow")
    private val instantFormat=DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm",Locale("ru")).withZone(moscow)
    private val graphite=Color.rgb(57,64,75)
    private val brandLine=Color.rgb(145,0,41)
    private val dark:Boolean get()=(resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES
    private fun colour(light:Int,darkValue:Int)= (if(dark) darkValue else light) or 0xff000000.toInt()
    private val burgundy:Int get()=colour(0x910029,0xF5A5B9)
    private val canvas:Int get()=colour(0xECF4F7,0x181D24)
    private val surface:Int get()=colour(0xFFFFFF,0x252B34)
    private val ink:Int get()=colour(0x2A3039,0xF4F6F8)
    private val muted:Int get()=colour(0x5E6774,0xC0C9D4)
    private val line:Int get()=colour(0xCBD6DC,0x48515E)

    override fun onCreate(savedInstanceState:Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        WindowCompat.setDecorFitsSystemWindows(window,false)
        render()
    }
    override fun onResume() {
        super.onResume()
        synchronized(gate){active=true}
        if(pendingQr!=null || pendingScanNotice!=null) completeScanReturn()
        else if(!scannerOpen) refresh()
    }
    override fun onPause() {
        synchronized(gate){active=false;epoch++}
        main.removeCallbacks(refreshTimer)
        codeInput?.text?.clear();query=""
        pairingDialog?.dismiss();pairingDialog=null
        hideData();loading=false;message=null
        render()
        super.onPause()
    }
    override fun onDestroy() {
        synchronized(gate){active=false;epoch++}
        pairingDialog?.dismiss();pairingDialog=null
        pendingQr=null;pendingScanNotice=null
        main.removeCallbacksAndMessages(null)
        worker.shutdownNow()
        super.onDestroy()
    }

    private fun store():EncryptedPersonalReaderStore =
        savedStore ?: personalStore(applicationContext).also { savedStore=it }
    private fun isActive()=synchronized(gate){active}
    private fun current(id:Long)=synchronized(gate){active && epoch==id}
    private fun hideData() {
        main.removeCallbacks(refreshTimer)
        detail?.dismiss();detail=null
        snapshot=null;access=null;localOnly=false
    }
    private fun begin():Long? {
        val id=synchronized(gate){if(!active)null else ++epoch} ?: return null
        hideData();loading=true;message=null
        render();return id
    }

    private fun refresh() {
        val id=begin() ?: return
        worker.execute {
            try {
                val record=store().load()
                if(record==null) {
                    main.post{if(current(id)){paired=false;loading=false;render()}}
                    return@execute
                }
                loadRecord(id,record,false)
            } catch (_:Exception) {
                main.post { if(current(id)) {
                    paired=true;loading=false;message="Не удалось прочитать защищённое подключение. Данные не показаны."
                    render()
                } }
            }
        }
    }

    private fun startQrScanner() {
        if(!isActive() || loading || scannerOpen)return
        codeInput?.text?.clear()
        scannerOpen=true
        // Explicit internal Activity, not an external scan/camera intent.
        try {
            startActivityForResult(Intent(this,PersonalQrScanActivity::class.java),PersonalQrScanActivity.REQUEST)
        }catch(_:Exception) {
            scannerOpen=false
            message="Камера недоступна. Введите код подключения вручную."
            render()
        }
    }

    override fun onActivityResult(requestCode:Int,resultCode:Int,data:Intent?) {
        super.onActivityResult(requestCode,resultCode,data)
        if(requestCode!=PersonalQrScanActivity.REQUEST)return
        scannerOpen=false
        val code=if(resultCode==RESULT_OK)data?.getStringExtra(PersonalQrScanActivity.EXTRA_CODE) else null
        data?.removeExtra(PersonalQrScanActivity.EXTRA_CODE)
        pendingQr=code?.takeIf{it.toByteArray(Charsets.UTF_8).size<=2048}
        pendingScanNotice=if(pendingQr==null) "Сканирование не завершено. Можно ввести код вручную." else null
        // Activity result may arrive before onResume; no request is started
        // until the activity is again foreground and the user confirms.
        if(isActive())completeScanReturn()
    }

    private fun completeScanReturn() {
        if(!isActive())return
        val code=pendingQr
        val note=pendingScanNotice
        pendingQr=null;pendingScanNotice=null
        if(code!=null)confirmPair(code)
        else if(note!=null) {
            tab=2
            synchronized(gate){epoch++}
            hideData();loading=false;message=note;render()
        }
    }

    private fun confirmPair(code:String) {
        if(!isActive())return
        codeInput?.text?.clear()
        val candidate=try {
            PersonalReaderPair.parse(code,BuildConfig.PERSONAL_ORIGIN)
        }catch(_:Exception) {
            synchronized(gate){epoch++}
            tab=2;hideData();loading=false
            message="Код подключения не принят. Получите QR в приложении на ПК и повторите."
            render();return
        }
        // Never allow an unparsed QR to pick a network destination. Even a
        // valid pinned LAN code must be explicitly confirmed by its recipient.
        synchronized(gate){epoch++}
        tab=2;hideData();loading=false;message=null;render()
        val target=candidate.origin.host+
            if(candidate.origin.port>0) ":"+candidate.origin.port else ""
        val source=if(candidate.isLan)"Сеть Wi-Fi — ваш ПК" else "Сервер личной синхронизации"
        pairingDialog?.dismiss()
        val dialog=AlertDialog.Builder(this).setTitle("Подключить телефон?")
            .setMessage("$source\nАдрес: $target\nПроверьте адрес на экране ПК. Разрешение только на чтение реестра и заседаний.")
            .setNegativeButton("Отмена",null)
            .setPositiveButton("Подключить"){_,_->if(isActive())pair(code)}
            .create()
        pairingDialog=dialog
        dialog.setOnDismissListener{if(pairingDialog===dialog)pairingDialog=null}
        dialog.show()
    }

    private fun pair(text:String) {
        codeInput?.text?.clear()
        val id=begin() ?: return
        worker.execute { loadRecord(id,PersonalReaderRecord(text,null),true) }
    }

    private fun loadRecord(id:Long,record:PersonalReaderRecord,replacement:Boolean) {
        if(!current(id))return
        try {
            val pair=PersonalReaderPair.parse(record.code,BuildConfig.PERSONAL_ORIGIN)
            val previous=if(replacement) PersonalReaderProtocol.replacementCursor(pair,store().load(),BuildConfig.PERSONAL_ORIGIN) else record.cursor
            if(!current(id))return
            val result=PersonalReaderProtocol.fetch(pair,previous)
            synchronized(gate) {
                if(!active || epoch!=id)return
                val now=System.currentTimeMillis()/1000
                if(!PersonalReaderDisplayPolicy.accessCurrent(result.access,now))
                    throw PersonalReadException(if(result.access.accessUntil<=now) PersonalReadKind.ACCESS_DENIED else PersonalReadKind.INVALID_RESPONSE)
                // The authenticated cursor is committed before showing a snapshot.
                store().save(PersonalReaderRecord(result.pairingCode ?: record.code,result.cursor))
            }
            main.post { if(current(id)) accept(result) }
        } catch(error:Exception) {
            var removed=false
            if(!replacement && (error as? PersonalReadException)?.kind==PersonalReadKind.ACCESS_DENIED) {
                synchronized(gate) {
                    if(active && epoch==id) {
                        try { store().disconnect();removed=true } catch(_:Exception) { }
                    }
                }
            }
            main.post { if(current(id)) {
                if(!replacement)paired=!removed
                hideData(); loading=false
                val reason=(error as? PersonalReadException)?.kind?.message ?: PersonalReadKind.UNAVAILABLE.message
                message=if(replacement) reason+" Новое подключение не сохранено. Если было прежнее, оно не удалено; данные скрыты."
                    else reason
                render()
            } }
        }
    }
    private fun accept(result:PersonalReaderResult) {
        val now=System.currentTimeMillis()/1000
        if(!PersonalReaderDisplayPolicy.accessCurrent(result.access,now)) {
            hideData();loading=false;message="Не удалось подтвердить актуальный доступ. Обновите статус.";render();return
        }
        paired=true;loading=false;message=null
        snapshot=result.snapshot;access=result.access;localOnly=result.localOnly;render()
        val delay=(result.access.accessUntil-now).coerceIn(1,60)*1000
        main.postDelayed(refreshTimer,delay)
    }
    private fun disconnect() {
        val id=begin() ?: return
        worker.execute {
            val ok=try { store().disconnect();true } catch(_:Exception) { false }
            main.post { if(current(id)) {
                paired=!ok;loading=false
                message=if(ok) "Локальный код удалён. Для отзыва серверного доступа используйте ПК."
                    else "Удаление ключа не подтверждено. Доступ скрыт; отзовите подключение на ПК."
                render()
            } }
        }
    }

    private fun dp(value:Int)=(value*resources.displayMetrics.density+0.5f).toInt()
    private fun vertical()=LinearLayout(this).apply { orientation=LinearLayout.VERTICAL }
    private fun horizontal()=LinearLayout(this).apply { orientation=LinearLayout.HORIZONTAL }
    private fun text(value:String,size:Float=15f,color:Int=ink,bold:Boolean=false)=TextView(this).apply {
        text=value;textSize=size;setTextColor(color)
        if(bold)setTypeface(Typeface.DEFAULT,Typeface.BOLD)
    }
    private fun pad(view:View,h:Int=16,v:Int=12) { view.setPadding(dp(h),dp(v),dp(h),dp(v)) }
    private fun label(value:String):TextView=text(value,13f,muted).apply { pad(this) }
    private fun button(value:String,action:()->Unit)=Button(this).apply {
        text=value;isAllCaps=false;setTextColor(burgundy);minHeight=dp(48);setOnClickListener{action()}
    }
    private fun epochText(value:Long)=instantFormat.format(Instant.ofEpochSecond(value))
    private fun hearing(raw:String):String? = CalendarAgenda.hearingLabel(raw)

    private fun showCaseDetail(c:PersonalReaderCase) {
        // A detached ListView row must not revive data after the access lease.
        val now=System.currentTimeMillis()/1000
        val currentSnapshot=snapshot
        if(!isActive() || currentSnapshot==null || access?.let{PersonalReaderDisplayPolicy.accessCurrent(it,now)}!=true) {
            hideData();loading=false;message="Не удалось подтвердить актуальный доступ. Обновите статус.";render();return
        }
        if(currentSnapshot.cases.none{it===c})return
        detail?.dismiss()
        val dialog=AlertDialog.Builder(this).setTitle("№ "+c.number.ifEmpty{"не указан"}).setMessage(
            listOfNotNull(c.courtName,c.instance,hearing(c.nextHearing),
                CalendarAgenda.BASIS_NOTICE,CalendarAgenda.snapshotNotice(currentSnapshot,now))
                .filter{it.isNotEmpty()}.joinToString("\n"))
            .setPositiveButton("Закрыть",null).create()
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        detail=dialog
        dialog.show()
    }

    private fun status():String {
        val values=mutableListOf<String>()
        if(loading)values.add("Проверяем доступ и снимок")
        message?.let{values.add(it)}
        access?.let { values.add("Доступ подтверждён: "+epochText(it.checkedAt)) }
        snapshot?.let{values.add(CalendarAgenda.snapshotNotice(it,System.currentTimeMillis()/1000))}
        if(access!=null && snapshot==null)values.add("Компьютер пока не передал снимок. Это не означает отсутствия дел.")
        if(access==null&&!loading)values.add("Подтверждённого доступа нет")
        if(access!=null && snapshot==null)values.add("Отсутствие снимка не подтверждает работу мониторинга.")
        return values.joinToString("\n")
    }

    private fun render() {
        // A foreground click after the access lease expires must not re-render data.
        if(access?.let{!PersonalReaderDisplayPolicy.accessCurrent(it,System.currentTimeMillis()/1000)}==true) {
            hideData();loading=false;message="Не удалось подтвердить актуальный доступ. Обновите статус."
        }
        val draft=if(isActive() && tab==2)codeInput?.text?.toString().orEmpty() else ""
        codeInput=null
        val root=vertical().apply { setBackgroundColor(canvas) }
        val header=vertical().apply { setBackgroundColor(graphite);pad(this,16,14) }
        header.addView(text("CourtMonitor",13f,Color.WHITE,true))
        val title=listOf("Реестр дел","Календарь заседаний","Личный аккаунт")[tab]
        header.addView(text(title,24f,Color.WHITE,true))
        header.addView(text("Личный просмотр · данные с компьютера",13f,Color.rgb(236,244,247)))
        root.addView(header)
        root.addView(View(this).apply{setBackgroundColor(brandLine)},LinearLayout.LayoutParams(-1,dp(3)))
        val bar=text(status(),13f,muted).apply { pad(this);setBackgroundColor(surface) }
        root.addView(bar)
        val content=when(tab) { 2->account(draft);1->calendar();else->cases() }
        root.addView(content,LinearLayout.LayoutParams(-1,0,1f))
        val navigation=horizontal().apply { setBackgroundColor(surface) }
        listOf("Дела","Календарь","Аккаунт").forEachIndexed { index,name ->
            val b=button(name){ codeInput?.text?.clear();query="";tab=index;render() }
            b.setTextColor(if(tab==index)burgundy else muted)
            b.isSelected=tab==index
            navigation.addView(b,LinearLayout.LayoutParams(0,dp(56),1f))
        }
        root.addView(navigation)
        ViewCompat.setOnApplyWindowInsetsListener(root){view,insets->
            val bars=insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            val ime=insets.getInsets(WindowInsetsCompat.Type.ime())
            view.setPadding(bars.left,bars.top,bars.right,maxOf(bars.bottom,ime.bottom))
            insets
        }
        setContentView(root)
        ViewCompat.requestApplyInsets(root)
    }

    private fun cases():View {
        val box=vertical()
        val search=EditText(this).apply {
            hint="Номер дела или суд";setTextColor(ink);setHintTextColor(muted);setSingleLine(true)
            setText(query);isSaveEnabled=false;importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO
            imeOptions=imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING;pad(this)
        }
        box.addView(search)
        box.addView(button("Обновить"){refresh()})
        val data=snapshot?.cases.orEmpty()
        if(access==null || snapshot==null) {
            box.addView(label("Сведения не показаны. Подключите телефон в разделе «Аккаунт» и дождитесь подтверждённого снимка."))
            return box
        }
        val empty=label("Нет записей в выборке. Это не подтверждает отсутствие судебных событий.")
        box.addView(empty)
        val list=ListView(this).apply { divider=ColorDrawable(line);dividerHeight=dp(1);setBackgroundColor(surface) }
        val adapter=CaseAdapter(data,query)
        list.adapter=adapter
        list.setOnItemClickListener { _,_,position,_ -> showCaseDetail(adapter.getItem(position)) }
        fun filtered(value:String) {
            query=value;adapter.applyQuery(value)
            empty.visibility=if(adapter.count==0)View.VISIBLE else View.GONE
        }
        filtered(query)
        search.addTextChangedListener(object:TextWatcher{
            override fun beforeTextChanged(s:CharSequence?,start:Int,count:Int,after:Int){}
            override fun onTextChanged(s:CharSequence?,start:Int,before:Int,count:Int){filtered(s?.toString().orEmpty())}
            override fun afterTextChanged(s:Editable?){}
        })
        box.addView(list,LinearLayout.LayoutParams(-1,0,1f))
        return box
    }

    private inner class CaseAdapter(all:List<PersonalReaderCase>,initial:String):BaseAdapter() {
        private val sorted=all.map{it to CalendarAgenda.parse(it.nextHearing)}.sortedWith(
            compareBy<Pair<PersonalReaderCase,HearingSlot?>>{it.second?.date ?: LocalDate.MAX}
                .thenBy{it.second?.time!=null}.thenBy{it.second?.time}.thenBy{it.first.number})
            .map{it.first}
        private var items:List<PersonalReaderCase> = emptyList()
        init { applyQuery(initial) }
        fun applyQuery(value:String) {
            val needle=value.trim().lowercase(Locale.ROOT)
            items=sorted.filter { c -> needle.isEmpty() ||
                listOf(c.number,c.courtName,c.instance).any{it.lowercase(Locale.ROOT).contains(needle)}
            }
            notifyDataSetChanged()
        }
        override fun getCount()=items.size
        override fun getItem(position:Int)=items[position]
        override fun getItemId(position:Int)=position.toLong()
        override fun getView(position:Int,convertView:View?,parent:ViewGroup?):View {
            val row=convertView as? LinearLayout ?: vertical().apply {
                pad(this);minimumHeight=dp(48);setBackgroundColor(surface)
                addView(text("",16f,ink,true)); addView(text("",14f,muted));addView(text("",13f,burgundy,true))
            }
            val item=getItem(position)
            (row.getChildAt(0) as TextView).text="№ "+item.number.ifEmpty{"не указан"}
            (row.getChildAt(1) as TextView).text=listOf(item.courtName,item.instance).filter{it.isNotEmpty()}.joinToString(" · ")
            val timing=row.getChildAt(2) as TextView
            timing.text=hearing(item.nextHearing).orEmpty()
            timing.visibility=if(timing.text.isEmpty())View.GONE else View.VISIBLE
            return row
        }
    }

    /** Native day/week/month agenda using only the already authenticated v3 snapshot. */
    private fun calendar():View {
        val box=vertical()
        val data=snapshot?.cases
        val available=access!=null && data!=null
        if(!available) {
            box.addView(button("Обновить"){refresh()}.apply{isEnabled=!loading})
            box.addView(label("Календарь не показан без подтверждённого доступа и снимка с компьютера."))
            return box
        }
        val today=CalendarAgenda.referenceDate(Instant.now())
        val anchor=calendarAnchor ?: today
        val index=AgendaIndex(data.orEmpty())
        val search=EditText(this).apply {
            hint="Номер дела или суд";setTextColor(ink);setHintTextColor(muted);setSingleLine(true)
            setText(query);isSaveEnabled=false;importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO
            imeOptions=imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING;pad(this,12,6)
        }
        box.addView(search)
        val modes=horizontal().apply { setBackgroundColor(surface) }
        AgendaMode.values().forEach { mode ->
            val selected=calendarMode==mode
            val b=button(mode.title){calendarMode=mode;calendarAnchor=anchor;render()}.apply {
                textSize=13f;minimumWidth=0;minWidth=0;setPadding(dp(2),0,dp(2),0)
                isSelected=selected;setTextColor(if(selected)burgundy else muted)
                contentDescription=if(mode==AgendaMode.UPCOMING)"Все предстоящие заседания" else mode.title
            }
            modes.addView(b,LinearLayout.LayoutParams(0,dp(48),1f))
        }
        box.addView(modes)
        val period=horizontal().apply { gravity=Gravity.CENTER_VERTICAL;setBackgroundColor(surface) }
        if(calendarMode!=AgendaMode.UPCOMING) {
            period.addView(button("‹"){
                calendarAnchor=CalendarAgenda.shift(calendarMode,anchor,-1);render()
            }.apply{contentDescription="Предыдущий период";minimumWidth=0;minWidth=0},
                LinearLayout.LayoutParams(dp(42),dp(48)))
        }
        val heading=text(CalendarAgenda.periodLabel(calendarMode,anchor,today),14f,ink,true)
            .apply{gravity=Gravity.CENTER;setPadding(dp(3),0,dp(3),0)}
        period.addView(heading,LinearLayout.LayoutParams(0,-2,1f))
        if(calendarMode!=AgendaMode.UPCOMING) {
            period.addView(button("›"){
                calendarAnchor=CalendarAgenda.shift(calendarMode,anchor,1);render()
            }.apply{contentDescription="Следующий период";minimumWidth=0;minWidth=0},
                LinearLayout.LayoutParams(dp(42),dp(48)))
        }
        period.addView(button("Сегодня"){
            calendarMode=AgendaMode.DAY;calendarAnchor=today;render()
        }.apply{textSize=12f;minimumWidth=0;minWidth=0;setPadding(dp(3),0,dp(3),0)},
            LinearLayout.LayoutParams(dp(72),dp(48)))
        box.addView(period)
        val list=ListView(this).apply {
            divider=ColorDrawable(line);dividerHeight=dp(1);setBackgroundColor(surface)
        }
        // Scroll the grid with the agenda: a small/landscape viewport must not
        // lose the list underneath a fixed six-week grid.
        val header=vertical().apply{setBackgroundColor(surface)}
        header.addView(label("В снимке только ближайшие заседания по делам. Полная история, личные задачи и сроки ещё не передаются."))
        header.addView(label(CalendarAgenda.BASIS_NOTICE))
        if(index.unrecognizedCount>0)header.addView(label("Во всём снимке не распознано дат заседаний: ${index.unrecognizedCount}. Проверьте записи в реестре дел или на ПК."))
        val grid=vertical()
        if(calendarMode==AgendaMode.WEEK || calendarMode==AgendaMode.MONTH)header.addView(grid)
        val caption=label("")
        header.addView(caption)
        header.addView(button("Обновить снимок"){refresh()}.apply{isEnabled=!loading})
        list.addHeaderView(header,null,false)
        val adapter=AgendaAdapter(today)
        list.adapter=adapter
        list.setOnItemClickListener { _,_,position,_ ->
            (list.getItemAtPosition(position) as? AgendaRow.Item)?.let{showCaseDetail(it.entry.case)}
        }
        fun filtered(value:String) {
            query=value
            val selection=index.select(calendarMode,anchor,today,value)
            adapter.applySelection(selection)
            val count=selection.days.sumOf{it.entries.size}
            caption.text=if(count==0)
                "Нет записей в выбранном периоде. Это не подтверждает отсутствие судебных событий."
            else "Записей в этом снимке: $count"
            if(calendarMode==AgendaMode.WEEK || calendarMode==AgendaMode.MONTH)
                populateCalendarGrid(grid,CalendarAgenda.cells(calendarMode,anchor,today,selection.counts),anchor,today)
        }
        filtered(query)
        search.addTextChangedListener(object:TextWatcher{
            override fun beforeTextChanged(s:CharSequence?,start:Int,count:Int,after:Int){}
            override fun onTextChanged(s:CharSequence?,start:Int,before:Int,count:Int){filtered(s?.toString().orEmpty())}
            override fun afterTextChanged(s:Editable?){}
        })
        box.addView(list,LinearLayout.LayoutParams(-1,0,1f))
        return box
    }

    private fun populateCalendarGrid(grid:LinearLayout,cells:List<AgendaCell>,anchor:LocalDate,today:LocalDate) {
        val weeks=cells.chunked(7)
        if(grid.childCount!=weeks.size+1) {
            grid.removeAllViews()
            val weekdays=horizontal()
            listOf("Пн","Вт","Ср","Чт","Пт","Сб","Вс").forEach { title ->
                val label=text(title,12f,muted,true).apply{gravity=Gravity.CENTER}
                weekdays.addView(label,LinearLayout.LayoutParams(0,dp(27),1f))
            }
            grid.addView(weekdays)
            weeks.forEach { week ->
                val row=horizontal()
                week.forEach { _ ->
                    val day=text("",14f,ink).apply {
                        gravity=Gravity.CENTER;isClickable=true;isFocusable=true
                    }
                    val params=LinearLayout.LayoutParams(0,dp(48),1f).apply {
                        setMargins(dp(1),dp(1),dp(1),dp(1))
                    }
                    row.addView(day,params)
                }
                grid.addView(row)
            }
        }
        // Reuse the native cells on every search, instead of allocating 42
        // new TextViews for each keystroke.
        weeks.forEachIndexed { rowIndex,week ->
            val row=grid.getChildAt(rowIndex+1) as LinearLayout
            week.forEachIndexed { column,cell ->
                val selected=cell.date==anchor
                val isToday=cell.date==today
                val day=row.getChildAt(column) as TextView
                day.text=cell.date.dayOfMonth.toString()+(if(cell.count>0)"\n"+cell.count else "")
                day.setTextColor(when {
                    selected -> Color.WHITE
                    cell.count>0 -> burgundy
                    !cell.inPeriod -> muted
                    else -> ink
                })
                day.setTypeface(Typeface.DEFAULT,if(cell.count>0 || isToday)Typeface.BOLD else Typeface.NORMAL)
                day.isSelected=selected
                day.setBackgroundColor(if(selected)graphite else if(isToday)canvas else surface)
                day.contentDescription=CalendarAgenda.dateLabel(cell.date)+", записей в снимке: "+cell.count+
                    (if(isToday)", сегодня" else "")+(if(selected)", выбрано" else "")
                day.setOnClickListener {
                    if(cell.date.year in 1900..9998) {
                        calendarMode=AgendaMode.DAY;calendarAnchor=cell.date;render()
                    }
                }
            }
        }
    }

    private sealed interface AgendaRow {
        data class Day(val date:LocalDate):AgendaRow
        data class Item(val entry:AgendaEntry):AgendaRow
    }
    private inner class AgendaAdapter(private val today:LocalDate):BaseAdapter() {
        private var items:List<AgendaRow> = emptyList()
        fun applySelection(selection:AgendaSelection) {
            items=buildList {
                selection.days.forEach { day ->
                    add(AgendaRow.Day(day.date))
                    day.entries.forEach{add(AgendaRow.Item(it))}
                }
            }
            notifyDataSetChanged()
        }
        override fun getCount()=items.size
        override fun getItem(position:Int)=items[position]
        override fun getItemId(position:Int)=position.toLong()
        override fun getViewTypeCount()=2
        override fun getItemViewType(position:Int)=if(getItem(position) is AgendaRow.Day)0 else 1
        override fun areAllItemsEnabled()=false
        override fun isEnabled(position:Int)=getItem(position) is AgendaRow.Item
        override fun getView(position:Int,convertView:View?,parent:ViewGroup?):View =
            when(val row=getItem(position)) {
                is AgendaRow.Day -> (convertView as? TextView ?: text("",14f,ink,true).apply {
                    pad(this,12,8);setBackgroundColor(canvas);setTypeface(Typeface.DEFAULT,Typeface.BOLD)
                }).apply { text=CalendarAgenda.groupTitle(row.date,today) }
                is AgendaRow.Item -> {
                    val cell=convertView as? LinearLayout ?: vertical().apply {
                        pad(this,12,10);minimumHeight=dp(48);setBackgroundColor(surface)
                        addView(text("",14f,burgundy,true));addView(text("",16f,ink,true));addView(text("",13f,muted))
                    }
                    val entry=row.entry
                    (cell.getChildAt(0) as TextView).text=entry.slot.timeLabel()
                    (cell.getChildAt(1) as TextView).text="№ "+entry.case.number.ifEmpty{"не указан"}
                    (cell.getChildAt(2) as TextView).text=listOf(entry.case.courtName,entry.case.instance)
                        .filter{it.isNotEmpty()}.joinToString(" · ")
                    cell
                }
            }
    }

    private fun account(draft:String):View {
        val body=vertical()
        val status=vertical().apply { setBackgroundColor(surface);pad(this) }
        status.addView(text("Подключение и доступ",17f,ink,true))
        val a=access
        if(a!=null) {
            if(localOnly) {
                status.addView(text("Локальный доступ ПК подтверждён",15f,ink,true))
                status.addView(text("Доступ через Wi-Fi. Подписка не требуется для этого личного подключения.",14f,muted))
            } else {
                status.addView(text("Подписка подтверждена",15f,ink,true))
                status.addView(text("Действует до "+epochText(a.subscriptionUntil),14f,muted))
            }
            status.addView(text("Разрешение телефона до "+epochText(a.accessUntil),14f,muted))
        }else status.addView(text("Доступ пока не подтверждён",15f,muted))
        body.addView(status)
        body.addView(label("Подключение телефона"))
        body.addView(label("На ПК откройте компонент локального подключения CourtMonitor. Подключите телефон к той же сети Wi-Fi."))
        if(BuildConfig.PERSONAL_ORIGIN.isEmpty()) {
            body.addView(label("Серверный способ не настроен; доступно личное подключение по QR в локальной сети."))
        }
        body.addView(button("Сканировать QR-код с ПК"){startQrScanner()}.apply{isEnabled=!loading&&!scannerOpen})
        run {
            body.addView(label("Можно также ввести код вручную. Код даёт разрешение только на просмотр; не пересылайте его."))
            val field=EditText(this).apply {
                hint="Код подключения";inputType=InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                setSingleLine(true);setText(draft);isSaveEnabled=false
                imeOptions=imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
                importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
                setTextColor(ink);setHintTextColor(muted);pad(this)
            }
            codeInput=field;body.addView(field)
            body.addView(button("Применить код"){
                val entered=field.text.toString();field.text.clear()
                if(entered.isNotEmpty()&&!loading)confirmPair(entered)
            }.apply{isEnabled=!loading})
            body.addView(button("Обновить статус"){refresh()}.apply{isEnabled=!loading})
            if(paired)body.addView(button("Отключить телефон"){
                AlertDialog.Builder(this).setTitle("Отключить телефон?")
                    .setMessage("Это удалит локальный ключ. Серверный доступ отзывается на ПК.")
                    .setNegativeButton("Отмена",null).setPositiveButton("Отключить"){_,_->field.text.clear();disconnect()}.show()
            }.apply{isEnabled=!loading})
        }
        return ScrollView(this).apply{addView(body)}
    }
}
