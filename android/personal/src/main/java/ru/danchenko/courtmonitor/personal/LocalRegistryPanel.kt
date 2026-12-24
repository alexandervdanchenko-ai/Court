package ru.danchenko.courtmonitor.personal

import android.app.AlertDialog
import android.content.Context
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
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
import ru.danchenko.courtmonitor.core.IndependentCaseDetailPresentation
import ru.danchenko.courtmonitor.core.PersonalDetailRow
import ru.danchenko.courtmonitor.core.LocalCaseFields
import ru.danchenko.courtmonitor.core.LocalCaseRecord
import ru.danchenko.courtmonitor.core.LocalCaseRegistry
import ru.danchenko.courtmonitor.core.LocalCaseStage
import ru.danchenko.courtmonitor.core.LocalRegistryController
import ru.danchenko.courtmonitor.core.LocalRegistryUiResult
import ru.danchenko.courtmonitor.core.PersonalReaderAccess
import ru.danchenko.courtmonitor.core.PersonalReaderCase
import ru.danchenko.courtmonitor.core.PersonalReaderDisplayPolicy
import ru.danchenko.courtmonitor.core.PersonalReaderSnapshot
import ru.danchenko.courtmonitor.core.PublicMonitorLink

/** Host must supply only the currently authenticated snapshot and binding.
 * This view has no PC transport, token, network, or direct storage access.
 */
internal data class RegistryPcView(val binding:String,val snapshot:PersonalReaderSnapshot,val access:PersonalReaderAccess) {
    override fun toString()="RegistryPcView(redacted)"
}

/** Independent native panel. Host owns the private store, one worker, UI
 * dispatcher, lifecycle and secure Activity. Local data remains independent
 * of any PC pairing; only explicit import/reconciliation reads live PC rows.
 */
internal class LocalRegistryPanel(
    context:Context,
    private val controller:LocalRegistryController,
    private val pcView:()->RegistryPcView?={null},
    private val openDocuments:((String)->Unit)?=null,
    private val requireNoDocuments:(String)->Unit={throw IllegalStateException("Document guard unavailable")},
    private val backgroundWorker:java.util.concurrent.Executor?=null,
    private val identityWorker:java.util.concurrent.Executor?=null,
):LinearLayout(context) {
    private val ui=CourtUi(context)
    private var state:LocalCaseRegistry?=null
    private var visibleScreen=false
    private var backgroundEpoch=0L
    private var busy=false
    private var archivedOnly=false
    private var currentDialog:AlertDialog?=null
    private var dialogPc:RegistryPcView?=null
    @Volatile private var authorizedPc:RegistryPcView?=null
    private val status=TextView(context)
    private val count=TextView(context)
    private val search=EditText(context)
    private val add=button("Добавить дело",CourtUi.Action.PRIMARY){showAdd()}
    private val importButton=button("Импорт с ПК"){showImport()}
    private val archive=button("Архив"){archivedOnly=!archivedOnly;render()}
    private val actions=button("Действия ▾"){showActions()}.apply{contentDescription="Открыть действия реестра"}
    private val rows=Rows()
    private val list=ListView(context)

    init {
        orientation=VERTICAL
        setBackgroundColor(ui.canvas)
        addView(ui.status(status))
        val tools=LinearLayout(context).apply {
            orientation=VERTICAL
            setPadding(ui.dp(12),ui.dp(8),ui.dp(12),ui.dp(6))
            addView(text("Поиск по номеру, суду или названию",13f,ui.muted,true))
            search.apply {
                hint="Поиск по локальному реестру";setSingleLine(true);secureInput(this)
                ui.field(this)
                addTextChangedListener(object:TextWatcher{
                    override fun beforeTextChanged(s:CharSequence?,start:Int,count:Int,after:Int){}
                    override fun onTextChanged(s:CharSequence?,start:Int,before:Int,count:Int){renderRows()}
                    override fun afterTextChanged(s:Editable?){}
                })
            }
            addView(search,LinearLayout.LayoutParams(-1,-2))
            addView(LinearLayout(context).apply {
                orientation=HORIZONTAL
                addView(add,LinearLayout.LayoutParams(0,-2,1f).apply{setMargins(0,ui.dp(6),ui.dp(3),0)})
                addView(importButton,LinearLayout.LayoutParams(0,-2,1f).apply{setMargins(ui.dp(3),ui.dp(6),0,0)})
            })
            addView(LinearLayout(context).apply{
                orientation=HORIZONTAL
                addView(archive,LinearLayout.LayoutParams(0,-2,1f).apply{setMargins(0,ui.dp(6),ui.dp(3),0)})
                addView(actions,LinearLayout.LayoutParams(0,-2,1f).apply{setMargins(ui.dp(3),ui.dp(6),0,0)})
            })
            addView(count.apply { textSize=13f;setTextColor(ui.muted);setPadding(0,ui.dp(8),0,0) })
        }
        addView(tools)
        list.apply {
            divider=android.graphics.drawable.ColorDrawable(ui.line)
            dividerHeight=ui.dp(1)
            setBackgroundColor(ui.surface)
            adapter=rows
            setOnItemClickListener{_,_,position,_->if(!busy)showRecord(rows.getItem(position))}
        }
        addView(list,LinearLayout.LayoutParams(-1,0,1f))
        status.text="Локальный реестр закрыт."
        render()
    }

    /** The containing Activity calls after unlocking/foreground selection. */
    fun openPanel() {
        if(visibleScreen)return
        visibleScreen=true
        refreshAuthorization();load(true)
    }

    /** Called on privacy lock, tab change, background or detach. */
    fun hidePanel() {
        visibleScreen=false; backgroundEpoch++
        authorizedPc=null;dialogPc=null
        controller.hide()
        currentDialog?.dismiss();currentDialog=null
        state=null;busy=false;search.text.clear()
        status.text="Локальный реестр закрыт."
        render()
    }

    override fun onDetachedFromWindow() {
        hidePanel()
        super.onDetachedFromWindow()
    }

    private fun now()=System.currentTimeMillis()/1000
    private fun currentPc():RegistryPcView?=try{
        pcView()?.takeIf{PublicMonitorLink.validRef(it.binding) && PersonalReaderDisplayPolicy.accessCurrent(it.access,now())}
    }catch(_:Exception){null}
    private fun samePc(captured:RegistryPcView)=authorizedPc?.let{
        it.binding==captured.binding && it.snapshot==captured.snapshot &&
            PersonalReaderDisplayPolicy.accessCurrent(it.access,now())
    }==true

    /** Access changes must hide only PC-derived choices, never a local editor. */
    fun refreshAuthorization(){
        authorizedPc=if(visibleScreen)currentPc() else null
        if(dialogPc?.let{!samePc(it)}==true){currentDialog?.dismiss();currentDialog=null;dialogPc=null}
        importButton.isEnabled=visibleScreen&&!busy&&state!=null&&authorizedPc!=null
    }

    private fun requirePc(captured:RegistryPcView){
        // Called on the serial disk worker immediately before the mutation.
        // Never consult Activity or widgets from the worker thread.
        if(!samePc(captured))throw IllegalStateException("PC access changed")
    }

    private fun secureInput(field:EditText) {
        field.isSaveEnabled=false
        field.importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        field.imeOptions=field.imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
    }
    private fun text(value:String,size:Float,color:Int,bold:Boolean=false)=TextView(context).apply{
        text=value;textSize=size;setTextColor(color)
        typeface=ui.font(bold)
    }
    private fun button(value:String,role:CourtUi.Action=CourtUi.Action.SECONDARY,run:()->Unit)=Button(context).apply{
        text=value;ui.style(this,role);setOnClickListener{run()}
    }

    private fun renderRows() {
        val query=search.text.toString().trim().lowercase(java.util.Locale.ROOT)
        val all=if(!visibleScreen)emptyList() else if(archivedOnly)state?.archived().orEmpty() else state?.active().orEmpty()
        rows.values=all.filter{item->
            val fields=item.fields
            query.isEmpty() || listOf(item.title,fields?.number.orEmpty(),fields?.court.orEmpty(),fields?.instance.orEmpty())
                .any{it.lowercase(java.util.Locale.ROOT).contains(query)}
        }
        rows.notifyDataSetChanged()
        count.text=if(!visibleScreen)"" else "В выборке: "+rows.count+" из "+all.size
    }
    private fun render() {
        add.isEnabled=visibleScreen&&!busy&&state!=null
        refreshAuthorization()
        archive.isEnabled=visibleScreen&&!busy&&state!=null
        archive.text=if(archivedOnly)"Активные" else "Архив"
        actions.isEnabled=visibleScreen&&!busy
        list.isEnabled=visibleScreen&&!busy
        renderRows()
    }
    private fun showActions(){
        if(!visibleScreen||busy)return
        refreshAuthorization()
        ui.menu(actions,listOf(CourtUi.MenuOption(1,"Обновить реестр"),
            CourtUi.MenuOption(2,"Сверить импорт с ПК",importButton.isEnabled),
            CourtUi.MenuOption(3,"Фоновый мониторинг",backgroundWorker!=null))){id->
            if(visibleScreen&&!busy)when(id){1->load(state==null);2->reconcileImported();3->showBackgroundSettings()}
        }
    }
    /** One local worker, epoch-guarded UI completion; never show a detached result. */
    private fun <T> backgroundTask(action:()->T,done:(Result<T>)->Unit) {
        val executor=backgroundWorker ?:return
        if(!visibleScreen||busy)return
        val epoch=backgroundEpoch
        busy=true;status.text="Читаем локальный фоновый мониторинг…";render()
        try{
            executor.execute{
                val result=runCatching(action)
                android.os.Handler(context.mainLooper).post{
                    if(visibleScreen&&backgroundEpoch==epoch){busy=false;render();done(result)}
                }
            }
        }catch(_:Exception){busy=false;status.text="Фоновый мониторинг недоступен.";render()}
    }
    private fun showBackgroundSettings(){
        backgroundTask({IndependentMonitorRuntime.settings(context.applicationContext)}){result->
            val options=result.getOrElse{
                showDialog(AlertDialog.Builder(context).setTitle("Фоновый мониторинг недоступен")
                    .setMessage("Не удалось прочитать локальный реестр или настройки. Проверка не начнётся без подтверждённых данных. Задачу Android можно выключить независимо от реестра.")
                    .setNegativeButton("Закрыть",null).setPositiveButton("Выключить"){_,_->
                        backgroundTask({IndependentMonitorRuntime.disable(context.applicationContext)}){r->
                            status.text=if(r.isSuccess)"Фоновый мониторинг выключен." else "Задача остановлена, сохранение отключения не подтверждено."
                        }
                    }.create());return@backgroundTask
            }
            val layout=LinearLayout(context).apply{orientation=VERTICAL;setPadding(ui.dp(16),ui.dp(8),ui.dp(16),ui.dp(8))}
            val note=if(options.enabled&&options.scheduled)"Фоновая проверка включена."
                else if(options.enabled)"Настройки сохранены, но задача Android отсутствует. Включите повторно."
                else "Фоновая проверка выключена."

            val progress=options.progress
            val stampFormat=java.time.format.DateTimeFormatter.ofPattern("dd.MM HH:mm").withZone(java.time.ZoneId.of("Europe/Moscow"))
            fun stamp(epoch:Long?)=epoch?.let{stampFormat.format(java.time.Instant.ofEpochSecond(it))} ?: "нет"
            val coverage="Подтверждённые результаты: ${progress.confirmed} из ${progress.selected}; ожидают проверки: ${progress.due}; приостановлены: ${progress.paused}. Последняя проверка: ${stamp(progress.latestConfirmed)}; самый давний результат: ${stamp(progress.oldestConfirmed)} (МСК)."
            val next=if(options.continuationPending)" Дополнительная партия ожидает запуска Android." else ""
            layout.addView(text(note+"\n$coverage$next\nТолько выбранные открытые карточки, даже без ПК. Целевой интервал не гарантирует частоту проверки каждого дела. Большой список проверяется партиями в ограниченном временном окне, без лимита дел. Android определяет фактическое время с учётом сети, батареи и ограничений сайтов; при капче проверка приостанавливается. После перезагрузки возобновляется после разблокировки. Неподдерживаемые: "+options.manualOnly,14f,ui.muted))
            val intervals=(listOf(15,30,60,120,360,720,1440)+options.interval).distinct().sorted()
            val spinner=android.widget.Spinner(context).apply{
                adapter=android.widget.ArrayAdapter(context,android.R.layout.simple_spinner_dropdown_item,intervals.map{"Целевой интервал: $it мин."})
                setSelection(intervals.indexOf(options.interval));minimumHeight=ui.dp(48)
            }
            layout.addView(spinner)
            val choices=ListView(context).apply{
                choiceMode=ListView.CHOICE_MODE_MULTIPLE
                adapter=android.widget.ArrayAdapter(context,android.R.layout.simple_list_item_multiple_choice,
                    options.choices.map{it.case.number+" · "+it.case.courtName})
                options.choices.forEachIndexed{i,o->setItemChecked(i,o.selected)}
                setBackgroundColor(ui.surface)
            }
            layout.addView(LinearLayout(context).apply{orientation=HORIZONTAL
                addView(button("Выбрать все"){options.choices.indices.forEach{choices.setItemChecked(it,true)}},LinearLayout.LayoutParams(0,-2,1f))
                addView(button("Снять все"){choices.clearChoices();choices.requestLayout()},LinearLayout.LayoutParams(0,-2,1f))
            })
            if(options.choices.isEmpty())layout.addView(text("Нет поддерживаемых дел. Заполните номер, суд, инстанцию и официальную ссылку либо импортируйте дело.",14f,ui.muted))
            layout.addView(choices,LinearLayout.LayoutParams(-1,minOf(ui.dp(300),(resources.displayMetrics.heightPixels*.34).toInt())))
            val dialog=AlertDialog.Builder(context).setTitle("Фоновый мониторинг телефона").setView(layout)
                .setNeutralButton("Закрыть",null)
                .setNegativeButton("Выключить"){_,_->
                    backgroundTask({IndependentMonitorRuntime.disable(context.applicationContext)}){r->
                        status.text=if(r.isSuccess)"Фоновый мониторинг выключен; прежние результаты сохранены."
                            else "Задача остановлена, сохранение отключения не подтверждено."
                    }
                }
                .setPositiveButton("Включить / сохранить"){_,_->
                    val selected=options.choices.filterIndexed{i,_->choices.isItemChecked(i)}.map{it.id}.toSet()
                    if(selected.isEmpty()){status.text="Выберите хотя бы одно поддерживаемое дело.";return@setPositiveButton}
                    val interval=intervals[spinner.selectedItemPosition]
                    backgroundTask({IndependentMonitorRuntime.configure(context.applicationContext,options.registryId,options.generation,selected,interval)}){r->
                        status.text=if(r.isSuccess)"Фоновый мониторинг включён. Android запустит проверку по своему расписанию."
                            else "Не удалось включить фоновый мониторинг. Проверьте актуальность реестра и повторите."
                    }
                }.create()
            showDialog(dialog);dialog.getButton(AlertDialog.BUTTON_POSITIVE)?.isEnabled=options.choices.isNotEmpty()
        }
    }
    private fun checkCaseNow(record:LocalCaseRecord){
        val current=state?.find(record.id)?.takeIf{it.revision==record.revision} ?:return
        val case=state?.monitorCandidate(current.id)?.takeIf(ru.danchenko.courtmonitor.core.PublicCourtMonitor::support) ?:return
        confirm("Проверить дело сейчас?","№ ${case.number}\nОдна проверка официальной открытой карточки. Фоновый режим и выбор других дел не изменяются; без учётных данных, документов и обхода проверки сайта."){
            backgroundTask({IndependentMonitorRuntime.checkNow(context.applicationContext,current.id,current.revision)}){result->
                when(val outcome=result.getOrNull()){
                    is ManualCheckResult.Completed->{
                        status.text=when(outcome.status){
                            ru.danchenko.courtmonitor.core.PublicCourtStatus.VERIFIED,ru.danchenko.courtmonitor.core.PublicCourtStatus.UNCHANGED->"Сведения подтверждены телефоном."
                            ru.danchenko.courtmonitor.core.PublicCourtStatus.MANUAL_REQUIRED->"Сайт требует ручную проверку; новые сведения не подтверждены."
                            ru.danchenko.courtmonitor.core.PublicCourtStatus.PARTIAL->"Карточка неполная; прежние сведения сохранены."
                            else->"Новые сведения не подтверждены; прежние сохранены."
                        }
                        state?.find(current.id)?.takeIf{it.revision==current.revision}?.let(::showBackgroundResult)
                    }
                    is ManualCheckResult.Wait->{
                        val stamp=java.time.Instant.ofEpochSecond(outcome.epochSeconds).atZone(java.time.ZoneId.of("Europe/Moscow"))
                            .format(java.time.format.DateTimeFormatter.ofPattern("dd.MM HH:mm:ss"))
                        status.text="Другая проверка ещё выполняется или действует пауза источника. Повторите после $stamp (МСК)."
                    }
                    ManualCheckResult.Blocked->status.text="Проверка пока недоступна: подтвердите точные реквизиты дела или пройдите ручную проверку источника."
                    ManualCheckResult.Changed->status.text="Дело или состояние проверки изменилось. Обновите список и повторите."
                    null->status.text="Не удалось проверить дело; прежние данные не удалены."
                }
            }
        }
    }
    private fun showBackgroundResult(record:LocalCaseRecord){
        backgroundTask({IndependentMonitorRuntime.finding(context.applicationContext,record.id)}){result->
            val entry=result.getOrElse{status.text="Не удалось прочитать результат проверки.";return@backgroundTask}
            if(entry==null){showDialog(AlertDialog.Builder(context).setTitle("Автономная проверка")
                .setMessage("Это дело пока не выбрано для фоновой проверки или его реквизиты изменились.")
                .setPositiveButton("Закрыть",null).create());return@backgroundTask}
            val observation=entry.observation
            val rows=mutableListOf<String>()
            fun stamp(epoch:Long)=java.time.Instant.ofEpochSecond(epoch).atZone(java.time.ZoneId.systemDefault())
                .format(java.time.format.DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm"))
            if(entry.lastAttempt>0)rows.add("Последняя попытка: "+stamp(entry.lastAttempt)) else rows.add("Ожидает первой проверки Android.")
            if(entry.lastError!=null)rows.add("Последняя попытка не подтвердила новые сведения: "+when(entry.lastError){
                "MANUAL_REQUIRED"->"требуется ручная проверка сайта"
                "IDENTITY_MISMATCH"->"реквизиты не совпадают"
                "PARTIAL"->"неполная карточка"
                "UNAVAILABLE"->"сайт недоступен"
                else->"источник не поддерживается"
            })
            observation?.let{o->
                rows.add("Последние подтверждённые сведения: "+stamp(o.checkedAt))
                if(o.status.isNotBlank())rows.add("Состояние: "+o.status)
                if(o.result.isNotBlank())rows.add("Результат: "+o.result)
                rows.add("Ближайшее заседание: "+(o.nextHearing ?: "не указано"))
                o.events.forEach{e->rows.add(listOf(e.date,e.time.orEmpty(),e.name,e.place,e.result).filter{it.isNotBlank()}.joinToString(" · "))}
            }
            val builder=AlertDialog.Builder(context).setTitle("Автономная проверка").setItems(rows.toTypedArray(),null)
                .setNegativeButton("Закрыть",null)
            if(entry.lastError in listOf("MANUAL_REQUIRED","IDENTITY_MISMATCH","UNSUPPORTED"))builder.setPositiveButton("После ручной проверки"){_,_->
                confirm("Разрешить повторную проверку?","Продолжайте только если самостоятельно проверили сайт и реквизиты. Программа не обходит капчу."){
                    backgroundTask({IndependentMonitorRuntime.resume(context.applicationContext,record.id)}){r->
                        status.text=if(r.isSuccess)"Повторная проверка разрешена." else "Не удалось возобновить проверку."
                    }
                }
            }
            showDialog(builder.create())
        }
    }

    private fun load(create:Boolean) {
        if(!visibleScreen||busy)return
        busy=true;status.text="Читаем защищённый локальный реестр";render()
        val done:(LocalRegistryUiResult)->Unit={result->
            busy=false
            when(result){
                is LocalRegistryUiResult.Ready->{state=result.state;status.text="Локальный реестр телефона. ПК не изменяется."}
                LocalRegistryUiResult.Failed->{state=null;status.text="Не удалось прочитать реестр. Данные не показаны и не заменены."}
            }
            render()
        }
        val started=if(create)controller.open(done) else controller.reload(done)
        if(!started){busy=false;status.text="Предыдущая операция завершается. Повторите обновление.";render()}
    }
    private fun change(edit:(LocalCaseRegistry)->LocalCaseRegistry,done:(Boolean)->Unit={}) {
        val before=state ?: return
        if(!visibleScreen||busy)return
        busy=true;status.text="Сохраняем локальное изменение";render()
        val started=controller.change(before.generation,edit){result->
            busy=false
            val ok=result is LocalRegistryUiResult.Ready
            if(result is LocalRegistryUiResult.Ready)state=result.state
            status.text=if(ok)"Локальное изменение сохранено. ПК не изменён."
                else "Не удалось сохранить. Обновите реестр и повторите действие."
            render();done(ok)
        }
        if(!started){busy=false;status.text="Предыдущая операция завершается.";render();done(false)}
    }

    private fun showDialog(dialog:AlertDialog,source:RegistryPcView?=null) {
        currentDialog?.dismiss()
        currentDialog=dialog;dialogPc=source
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        dialog.setOnDismissListener{if(currentDialog===dialog){currentDialog=null;dialogPc=null}}
        dialog.show()
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }
    private fun confirm(title:String,message:String,source:RegistryPcView?=null,run:()->Unit) {
        showDialog(AlertDialog.Builder(context).setTitle(title).setMessage(message)
            .setNegativeButton("Отмена",null).setPositiveButton("Подтвердить"){_,_->if(visibleScreen&&!busy)run()}.create(),source)
    }

    private fun form(title:String,initial:List<Triple<String,String,Boolean>>,submit:(List<String>,(Boolean)->Unit)->Unit) {
        val body=LinearLayout(context).apply{
            orientation=VERTICAL;setPadding(ui.dp(16),ui.dp(8),ui.dp(16),ui.dp(8))
        }
        val fields=initial.map{(label,value,multiline)->
            body.addView(text(label,13f,ui.muted,true))
            EditText(context).apply{
                setText(value);secureInput(this);ui.field(this)
                if(multiline){inputType=InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
                    minLines=3;maxLines=8;gravity=android.view.Gravity.TOP}
                else setSingleLine(true)
                secureInput(this)
                body.addView(this,LinearLayout.LayoutParams(-1,-2).apply{setMargins(0,ui.dp(3),0,ui.dp(10))})
            }
        }
        val error=text("",13f,ui.danger)
        body.addView(error)
        val dialog=AlertDialog.Builder(context).setTitle(title).setView(ScrollView(context).apply{addView(body)})
            .setNegativeButton("Отмена",null).setPositiveButton("Сохранить",null).create()
        showDialog(dialog)
        dialog.getButton(AlertDialog.BUTTON_POSITIVE).apply{
            minHeight=ui.dp(48)
            setOnClickListener{
                if(!visibleScreen||busy)return@setOnClickListener
                isEnabled=false;error.text=""
                submit(fields.map{it.text.toString()}){ok->
                    if(ok)dialog.dismiss()
                    else if(dialog.isShowing){isEnabled=true;error.text="Сведения не сохранены. Проверьте поля и повторите."}
                }
            }
        }
    }

    private fun identityInput(fields:LocalCaseFields)=listOf(
        Triple("Номер дела",fields.number,false),Triple("Суд",fields.court,false),
        Triple("Инстанция",fields.instance,false),Triple("Публичная ссылка (не личный кабинет)",fields.publicUrl.orEmpty(),false),
        Triple("УИД, если известен",fields.uid.orEmpty(),false))
    private fun identity(values:List<String>):LocalCaseFields? {
        val raw=values[3].trim()
        val url=if(raw.isEmpty())null else PublicMonitorLink.fromUserInput(raw) ?: return null
        return LocalCaseFields(values[0].trim(),values[1].trim(),values[2].trim(),url,values[4].trim().ifEmpty{null})
    }

    private fun showAdd() {
        showDialog(AlertDialog.Builder(context).setTitle("Добавить дело")
            .setItems(arrayOf("По официальной ссылке","Заполнить вручную")){_,which->
                if(!visibleScreen||busy)return@setItems
                if(which==0)showAddByLink() else showAddManual()
            }.setNegativeButton("Отмена",null).create())
    }
    private fun showAddByLink(){
        form("Добавить по официальной ссылке",listOf(Triple("Ссылка на открытую карточку дела","",false))){values,done->
            val url=PublicMonitorLink.fromUserInput(values[0].trim()) ?:run{done(false);return@form}
            change({it.addManual(LocalCaseFields(publicUrl=url),now=now())}){ok->
                done(ok)
                if(ok){
                    val row=state?.active()?.singleOrNull{it.fields?.publicUrl==url}
                    if(row!=null && ru.danchenko.courtmonitor.core.PublicCourtMonitor.isDiscoverable(url))promptIdentity(row)
                    else status.text="Ссылка сохранена. Для этого источника заполните реквизиты вручную или откройте карточку суда."
                }
            }
        }
    }
    /** Explicit public GET only after the user saves a link and confirms this
     * request. The network executor never holds the registry/document gate. */
    private fun promptIdentity(record:LocalCaseRecord){
        val url=record.fields?.publicUrl ?:return
        if(record.pc!=null || record.stage!=LocalCaseStage.ACTIVE ||
            !ru.danchenko.courtmonitor.core.PublicCourtMonitor.isDiscoverable(url))return
        confirm("Получить реквизиты с сайта суда?",
            "Программа откроет только указанную публичную карточку и предложит номер, суд, инстанцию и УИД. Сохранение найденных реквизитов потребует отдельного подтверждения. При капче запрос прекратится."){
            val executor=identityWorker ?:return@confirm
            val epoch=backgroundEpoch
            val captured=state?.find(record.id)
            if(captured==null || captured.revision!=record.revision || captured.fields?.publicUrl!=url)return@confirm
            busy=true;status.text="Проверяем публичную карточку суда…";render()
            try{
                executor.execute{
                    val result=ru.danchenko.courtmonitor.core.PublicCourtMonitor.discoverIdentity(url,now())
                    android.os.Handler(context.mainLooper).post{
                        if(!visibleScreen || backgroundEpoch!=epoch)return@post
                        busy=false;render()
                        if(state?.find(record.id)?.revision!=record.revision){status.text="Дело изменилось; повторите проверку.";return@post}
                        when(result){
                            is ru.danchenko.courtmonitor.core.PublicCaseIdentityDiscovery.Candidate->{
                                val found=result.identity
                                confirm("Подтвердить реквизиты дела?",
                                    listOf("№ "+found.number,found.court,found.instance,"УИД: "+(found.uid ?: "не указан"),found.canonicalUrl,
                                        "Будут заполнены только согласующиеся реквизиты. Ссылка, заметки и документы сохраняются.").joinToString("\n")){
                                    change({it.confirmDiscoveredIdentity(record.id,record.revision,found,true,now())}){ok->
                                        val eligible=state?.monitorCandidate(record.id)?.let(ru.danchenko.courtmonitor.core.PublicCourtMonitor::support)==true
                                        status.text=if(ok&&eligible)"Реквизиты подтверждены. Дело можно выбрать для автономного мониторинга."
                                            else if(ok)"Реквизиты подтверждены. Для этого суда пока нужна ручная проверка: часовой пояс или автоматический источник не подтверждён."
                                            else "Реквизиты не сохранены: конфликт или дело изменилось. Проверьте карточку вручную."
                                    }
                                }
                            }
                            is ru.danchenko.courtmonitor.core.PublicCaseIdentityDiscovery.Failed->{
                                status.text=when(result.reason){
                                    ru.danchenko.courtmonitor.core.PublicCourtStatus.MANUAL_REQUIRED->"Сайт требует ручную проверку. Ссылка сохранена; откройте карточку суда."
                                    ru.danchenko.courtmonitor.core.PublicCourtStatus.IDENTITY_MISMATCH->"Реквизиты неоднозначны или не совпадают. Ссылка сохранена."
                                    else->"Не удалось подтвердить реквизиты. Ссылка и прежние сведения сохранены."
                                }
                            }
                        }
                    }
                }
            }catch(_:Exception){busy=false;status.text="Не удалось начать проверку; ссылка сохранена.";render()}
        }
    }

    private fun showAddManual() {
        form("Новое локальное дело",identityInput(LocalCaseFields())+
            listOf(Triple("Название","",false),Triple("Личная заметка","",true))){values,done->
            val fields=identity(values) ?: run{done(false);return@form}
            if(fields.number.isBlank() && fields.publicUrl==null){done(false);return@form}
            if(fields.publicUrl!=null && PublicMonitorLink.safeUrl(fields.publicUrl)==null){done(false);return@form}
            change({it.addManual(fields,values[5],values[6],now())},done)
        }
    }

    private fun showRecord(record:LocalCaseRecord){
        val candidate=state?.monitorCandidate(record.id)
        if(backgroundWorker==null || candidate==null){renderRecord(record,emptyList());return}
        backgroundTask({IndependentMonitorRuntime.finding(context.applicationContext,record.id)}){result->
            // Never reopen a stale row after the asynchronous local store read.
            val current=state?.find(record.id)?.takeIf{it.revision==record.revision} ?:return@backgroundTask
            val exact=state?.monitorCandidate(current.id)
            if(exact!=candidate)return@backgroundTask
            val rows=result.fold({IndependentCaseDetailPresentation.rows(exact,it)},
                {listOf(PersonalDetailRow("Проверка сайта на телефоне","",true),
                    PersonalDetailRow("Результат","Не удалось прочитать сохранённые результаты проверки телефона."))})
            renderRecord(current,rows)
        }
    }
    private fun renderRecord(record:LocalCaseRecord,independentRows:List<PersonalDetailRow>){
        val fields=record.fields ?: return
        val link=record.pc
        val c=PersonalReaderCase(fields.number,fields.court,fields.instance,link?.hearing.orEmpty(),
            link?.caseRef,fields.publicUrl,fields.uid,link?.publicDetails)
        val notice=when{
            link?.identityConflict==true->"Требуется сверка. Показаны ранее сохранённые данные; переход к карточке отключён до сверки."
            link?.publicDetailsGenerated!=null->"Публичные реквизиты сохранены при явном импорте. "+
                CalendarAgenda.snapshotNotice(PersonalReaderSnapshot(requireNotNull(link.publicDetailsGenerated),emptyList()),now())
            record.publicIdentityCheckedAt!=null->"Реквизиты подтверждены с публичной карточки суда; расписание требует отдельной проверки."
            else->"Локальная запись на телефоне; отсутствующие публичные реквизиты не подставляются."
        }
        val allowed={visibleScreen&&!busy&&state?.find(record.id)!=null}
        val linkAllowed={allowed()&&state?.find(record.id)?.let{it.pc?.identityConflict!=true && it.fields?.publicUrl==fields.publicUrl}==true}
        val dialog=PersonalPublicDetailView.create(context,c,notice,allowed,
            {status.text="Официальная ссылка недоступна или запись изменилась."},
            more={state?.find(record.id)?.let(::showRecordActions)},linkAllowed=linkAllowed,independentRows=independentRows)
        showDialog(dialog)
    }
    private fun showRecordActions(record:LocalCaseRecord) {
        val fields=record.fields ?: return
        val body=LinearLayout(context).apply{
            orientation=VERTICAL;setPadding(ui.dp(16),ui.dp(8),ui.dp(16),ui.dp(8))
            addView(text("№ "+fields.number.ifEmpty{"не указан"},17f,ui.ink,true))
            addView(text(listOf(fields.court,fields.instance).filter{it.isNotBlank()}.joinToString(" · "),14f,ui.muted))
            fields.publicUrl?.let{addView(text(it,13f,ui.muted))}
            if(record.notes.isNotBlank())addView(text(record.notes,15f,ui.ink))
            if(record.pc?.identityConflict==true)addView(text("Сопоставление требует проверки.",14f,ui.warning,true))
        }
        val dialog=AlertDialog.Builder(context).setTitle(record.title.ifBlank{"Локальное дело"})
            .setView(ScrollView(context).apply{addView(body)})
            .setNegativeButton("Закрыть",null).create()
        fun action(label:String,role:CourtUi.Action=CourtUi.Action.SECONDARY,run:()->Unit){
            body.addView(button(label,role){dialog.dismiss();run()}.apply{
                layoutParams=LinearLayout.LayoutParams(-1,-2).apply{setMargins(0,ui.dp(8),0,0)}
            })
        }
        action("Название и заметка",CourtUi.Action.PRIMARY){
            form("Личные сведения",listOf(Triple("Название",record.title,false),Triple("Личная заметка",record.notes,true))){v,done->
                change({it.editLocal(record.id,record.revision,v[0],v[1],now())},done)
            }
        }
        openDocuments?.let{open->action("Документы (локально)"){open(record.id)}}
        if(backgroundWorker!=null&&record.stage==LocalCaseStage.ACTIVE){
            action("Автономная проверка: результат"){showBackgroundResult(record)}
            if((record.publicIdentityCheckedAt!=null || record.pc!=null) &&
                state?.monitorCandidate(record.id)?.let(ru.danchenko.courtmonitor.core.PublicCourtMonitor::support)==true)
                action("Проверить дело сейчас"){checkCaseNow(record)}
        }
        if(record.pc==null) {
            if(identityWorker!=null && record.stage==LocalCaseStage.ACTIVE && ru.danchenko.courtmonitor.core.PublicCourtMonitor.isDiscoverable(fields.publicUrl))
                action("Получить реквизиты с сайта суда"){promptIdentity(record)}
            action("Уточнить реквизиты"){
                form("Реквизиты локального дела",identityInput(fields)){v,done->
                    val fields=identity(v);if(fields==null)done(false) else change({it.editManualFields(record.id,record.revision,fields,true,now())},done)
                }
            }
            if(fields.publicUrl!=null && currentPc()!=null)action("Связать с записью ПК"){showLink(record)}
        }else if(record.pc?.identityConflict==true && currentPc()!=null) {
            action("Сверить конфликт"){showConflict(record)}
        }
        val isArchive=record.stage==LocalCaseStage.ARCHIVED
        action(if(isArchive)"Вернуть из архива" else "Перенести в архив"){
            confirm(if(isArchive)"Вернуть дело?" else "Архивировать дело?",
                "Изменение только на телефоне. Данные на ПК не меняются."){
                change({if(isArchive)it.restoreArchived(record.id,record.revision,true,now())
                    else it.archive(record.id,record.revision,true,now())})
            }
        }
        action("Удалить локальную запись",CourtUi.Action.DANGER){
            confirm("Удалить локальную запись?",
                "Сначала удалите документы из карточки. Реквизиты, название и заметка будут удалены из реестра телефона. Запись на ПК не удаляется."){
                change({requireNoDocuments(record.id);it.delete(record.id,record.revision,true,now())})
            }
        }
        showDialog(dialog)
    }

    private fun pcLabel(case:PersonalReaderCase)=listOf("№ "+case.number,case.courtName,case.instance,case.publicUrl.orEmpty())
        .filter{it.isNotBlank()}.joinToString("\n")

    private fun reconcileImported(){
        refreshAuthorization()
        val captured=authorizedPc ?: return
        confirm("Сверить ранее импортированные дела?",
            "Только текущий подтверждённый снимок ПК. Личные заметки и локальные записи сохраняются; ПК не меняется.",captured){
            if(!samePc(captured))return@confirm
            change({requirePc(captured);it.refreshImported(captured.binding,captured.snapshot,now())})
        }
    }

    private fun showImport() {
        refreshAuthorization();val captured=authorizedPc ?: return
        val known=state?.entries.orEmpty().mapNotNull{it.pc?.takeIf{p->p.binding==captured.binding}?.caseRef}.toSet()
        val localUrls=state?.entries.orEmpty().mapNotNull{it.fields?.publicUrl}.toSet()
        val cases=captured.snapshot.cases.filter{PublicMonitorLink.eligible(it) &&
            it.caseRef?.let{ref->ref !in known}==true && it.publicUrl?.let{url->url !in localUrls}==true}
        if(cases.isEmpty()){status.text="Нет новых записей. Ручное дело можно связать через его карточку.";return}
        val selected=BooleanArray(cases.size)
        val labels=cases.map(::pcLabel).toTypedArray()
        showDialog(AlertDialog.Builder(context).setTitle("Выберите дела для локального импорта")
            .setMultiChoiceItems(labels,selected){_,i,on->selected[i]=on}
            .setNegativeButton("Отмена",null).setPositiveButton("Импортировать"){_,_->
                if(!samePc(captured)){status.text="Снимок или доступ изменился. Повторите выбор.";return@setPositiveButton}
                val refs=cases.indices.filter{selected[it]}.mapNotNull{cases[it].caseRef}.toSet()
                if(refs.isNotEmpty())change({requirePc(captured);it.importSelected(captured.binding,captured.snapshot,refs,true,now())})
            }.create(),captured)
    }

    private fun showLink(record:LocalCaseRecord) {
        refreshAuthorization();val captured=authorizedPc ?: return
        val cases=captured.snapshot.cases.filter{PublicMonitorLink.eligible(it)}
        if(cases.isEmpty()){status.text="В снимке нет записей со стабильной связью.";return}
        showDialog(AlertDialog.Builder(context).setTitle("Выберите точную публичную карточку")
            .setItems(cases.map(::pcLabel).toTypedArray()){_,index->
                val case=cases[index]
                confirm("Связать локальную запись?",pcLabel(case)+"\nДопустима только точная публичная карточка. Личные заметки сохраняются; ПК не меняется.",captured){
                    if(!samePc(captured)){status.text="Снимок или доступ изменился. Повторите выбор.";return@confirm}
                    val ref=case.caseRef ?: return@confirm
                    change({requirePc(captured);it.linkManual(record.id,record.revision,captured.binding,captured.snapshot,ref,true,now())})
                }
            }.setNegativeButton("Отмена",null).create(),captured)
    }

    private fun showConflict(record:LocalCaseRecord) {
        refreshAuthorization();val captured=authorizedPc ?: return
        val source=record.pc ?: return
        if(source.binding!=captured.binding){status.text="Нужен снимок того же источника ПК.";return}
        val case=captured.snapshot.cases.singleOrNull{it.caseRef==source.caseRef} ?: run{status.text="Карточка не найдена в текущем снимке. Предыдущие сведения сохранены.";return}
        confirm("Подтвердить сверку карточки?",
            "Прежняя ссылка: "+record.fields?.publicUrl+"\nНовые сведения:\n"+pcLabel(case)+"\nПК не меняется.",captured){
            if(!samePc(captured)){status.text="Снимок или доступ изменился.";return@confirm}
            change({requirePc(captured);it.resolveConflict(record.id,record.revision,captured.binding,captured.snapshot,true,now())})
        }
    }

    private inner class Rows:BaseAdapter(){
        var values:List<LocalCaseRecord> = emptyList()
        override fun getCount()=values.size
        override fun getItem(position:Int)=values[position]
        override fun getItemId(position:Int)=position.toLong()
        override fun getView(position:Int,convertView:View?,parent:ViewGroup?):View{
            val row=convertView as? LinearLayout ?: LinearLayout(context).apply{
                orientation=VERTICAL;minimumHeight=ui.dp(48)
                setPadding(ui.dp(14),ui.dp(9),ui.dp(14),ui.dp(9))
                setBackgroundColor(ui.surface)
                addView(text("",16f,ui.ink,true));addView(text("",13f,ui.muted));addView(text("",13f,ui.muted))
            }
            val item=getItem(position);val fields=item.fields
            (row.getChildAt(0) as TextView).text=item.title.ifBlank{"№ "+fields?.number.orEmpty().ifBlank{"не указан"}}
            (row.getChildAt(1) as TextView).text=listOf(fields?.number.orEmpty(),fields?.court.orEmpty(),fields?.instance.orEmpty())
                .filter{it.isNotBlank()}.joinToString(" · ")
            (row.getChildAt(2) as TextView).apply{
                setTextColor(if(item.pc?.identityConflict==true)ui.warning else ui.muted)
                text=when{item.pc?.identityConflict==true->"Требуется сверка";item.pc!=null->"Связано с ПК";else->"Локальная запись"}
            }
            return row
        }
    }
}
