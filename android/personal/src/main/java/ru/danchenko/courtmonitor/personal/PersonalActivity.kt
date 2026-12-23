package ru.danchenko.courtmonitor.personal

import android.app.Activity
import android.app.AlertDialog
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
    private var codeInput:EditText?=null
    private var detail:AlertDialog?=null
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
        WindowCompat.setDecorFitsSystemWindows(window,false)
        render()
    }
    override fun onResume() {
        super.onResume()
        synchronized(gate){active=true}
        refresh()
    }
    override fun onPause() {
        synchronized(gate){active=false;epoch++}
        main.removeCallbacks(refreshTimer)
        codeInput?.text?.clear();query=""
        hideData();loading=false;message=null
        render()
        super.onPause()
    }
    override fun onDestroy() {
        synchronized(gate){active=false;epoch++}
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
        snapshot=null;access=null
    }
    private fun begin():Long? {
        val id=synchronized(gate){if(!active)null else ++epoch} ?: return null
        hideData();loading=true;message=null
        render();return id
    }

    private fun refresh() {
        val id=begin() ?: return
        if(BuildConfig.PERSONAL_ORIGIN.isEmpty()) {
            loading=false;message="Адрес сервера не настроен для этой сборки."
            render();return
        }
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

    private fun pair(text:String) {
        codeInput?.text?.clear()
        val id=begin() ?: return
        worker.execute { loadRecord(id,PersonalReaderRecord(text,null),true) }
    }

    private fun loadRecord(id:Long,record:PersonalReaderRecord,replacement:Boolean) {
        if(!current(id))return
        try {
            val pair=PersonalReaderPair.parse(record.code,BuildConfig.PERSONAL_ORIGIN)
            val result=PersonalReaderProtocol.fetch(pair,record.cursor)
            synchronized(gate) {
                if(!active || epoch!=id)return
                // The authenticated cursor is committed before showing a snapshot.
                store().save(PersonalReaderRecord(record.code,result.cursor))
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
                message=(error as? PersonalReadException)?.kind?.message ?: PersonalReadKind.UNAVAILABLE.message
                render()
            } }
        }
    }
    private fun accept(result:PersonalReaderResult) {
        val now=System.currentTimeMillis()/1000
        if(result.access.accessUntil<=now) {
            hideData();loading=false;message=PersonalReadKind.ACCESS_DENIED.message;render();return
        }
        paired=true;loading=false;message=null
        snapshot=result.snapshot;access=result.access;render()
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
    private fun day(raw:String):LocalDate? {
        val head=raw.trim().substringBefore(' ')
        return try { LocalDate.parse(head) } catch(_:Exception) {
            try{ LocalDate.parse(head,DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale("ru")))}catch(_:Exception){null}
        }
    }
    private fun hearing(raw:String):String? {
        val date=day(raw) ?: return null
        val time=Regex("\\b(?:[01]?\\d|2[0-3]):[0-5]\\d\\b").find(raw)?.value
        return date.format(DateTimeFormatter.ofPattern("dd.MM.uuuu",Locale("ru")))+" · "+(time ?: "время не указано")
    }
    private fun status():String {
        val values=mutableListOf<String>()
        if(loading)values.add("Проверяем доступ и снимок")
        message?.let{values.add(it)}
        access?.let { values.add("Доступ подтверждён: "+epochText(it.checkedAt)) }
        snapshot?.let{values.add("Снимок на "+epochText(it.generated))}
        if(access==null&&!loading)values.add("Подтверждённого доступа нет")
        if(access!=null)values.add("Снимок не подтверждает непрерывную работу мониторинга.")
        return values.joinToString("\n")
    }

    private fun render() {
        val draft=if(isActive() && tab==2)codeInput?.text?.toString().orEmpty() else ""
        codeInput=null
        val root=vertical().apply { setBackgroundColor(canvas) }
        val header=vertical().apply { setBackgroundColor(graphite);pad(this,16,14) }
        header.addView(text("CourtMonitor",13f,Color.WHITE,true))
        val title=listOf("Реестр дел","Заседания","Личный аккаунт")[tab]
        header.addView(text(title,24f,Color.WHITE,true))
        header.addView(text("Личный просмотр · данные с компьютера",13f,Color.rgb(236,244,247)))
        root.addView(header)
        root.addView(View(this).apply{setBackgroundColor(brandLine)},LinearLayout.LayoutParams(-1,dp(3)))
        val bar=text(status(),13f,muted).apply { pad(this);setBackgroundColor(surface) }
        root.addView(bar)
        val content=if(tab==2)account(draft) else cases(tab==1)
        root.addView(content,LinearLayout.LayoutParams(-1,0,1f))
        val navigation=horizontal().apply { setBackgroundColor(surface) }
        listOf("Дела","Заседания","Аккаунт").forEachIndexed { index,name ->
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

    private fun cases(hearingsOnly:Boolean):View {
        val box=vertical()
        val search=EditText(this).apply {
            hint="Номер дела или суд";setTextColor(ink);setHintTextColor(muted);setSingleLine(true)
            setText(query);isSaveEnabled=false;importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO;pad(this)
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
        val adapter=CaseAdapter(hearingsOnly,data,query)
        list.adapter=adapter
        list.setOnItemClickListener { _,_,position,_ ->
            val c=adapter.getItem(position)
            detail=AlertDialog.Builder(this).setTitle("№ "+c.number).setMessage(
                listOfNotNull(c.courtName,c.instance,hearing(c.nextHearing)).filter{it.isNotEmpty()}.joinToString("\n"))
                .setPositiveButton("Закрыть",null).show()
        }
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

    private inner class CaseAdapter(val hearingsOnly:Boolean,private val all:List<PersonalReaderCase>,initial:String):BaseAdapter() {
        private var items:List<PersonalReaderCase> = emptyList()
        init { applyQuery(initial) }
        fun applyQuery(value:String) {
            val today=LocalDate.now(moscow)
            val needle=value.trim().lowercase()
            items=all.filter { c ->
                (!hearingsOnly || (day(c.nextHearing)?.let{!it.isBefore(today)}==true)) &&
                (needle.isEmpty() || listOf(c.number,c.courtName,c.instance).any{it.lowercase().contains(needle)})
            }.sortedWith(compareBy<PersonalReaderCase>{day(it.nextHearing) ?: LocalDate.MAX}.thenBy{it.nextHearing}.thenBy{it.number})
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

    private fun account(draft:String):View {
        val body=vertical()
        val status=vertical().apply { setBackgroundColor(surface);pad(this) }
        status.addView(text("Подписка и доступ",17f,ink,true))
        val a=access
        if(a!=null) {
            status.addView(text("Подписка подтверждена",15f,ink,true))
            status.addView(text("Действует до "+epochText(a.subscriptionUntil),14f,muted))
            status.addView(text("Разрешение телефона до "+epochText(a.accessUntil),14f,muted))
        }else status.addView(text("Статус подписки не подтверждён",15f,muted))
        body.addView(status)
        body.addView(label("Подключение телефона"))
        if(BuildConfig.PERSONAL_ORIGIN.isEmpty()) {
            body.addView(label("Сборка пока без подтверждённого адреса сервера."))
        }else{
            body.addView(label("Код формируется в кабинете ПК и позволяет только просматривать снимок."))
            val field=EditText(this).apply {
                hint="Код подключения";inputType=InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                setSingleLine(true);setText(draft);isSaveEnabled=false
                importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
                setTextColor(ink);setHintTextColor(muted);pad(this)
            }
            codeInput=field;body.addView(field)
            body.addView(button("Применить код"){
                val entered=field.text.toString();field.text.clear()
                if(entered.isNotEmpty()&&!loading)pair(entered)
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
