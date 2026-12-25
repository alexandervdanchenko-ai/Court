package ru.danchenko.courtmonitor.personal

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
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
import android.widget.CheckBox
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
import java.util.concurrent.Executor
import ru.danchenko.courtmonitor.core.LocalDocumentController
import ru.danchenko.courtmonitor.core.EncryptedPersonalReaderStore
import ru.danchenko.courtmonitor.core.EncryptedLocalMonitorStore
import ru.danchenko.courtmonitor.core.LocalMonitorState
import ru.danchenko.courtmonitor.core.LocalMonitorEntry
import ru.danchenko.courtmonitor.core.PublicCourtMonitor
import ru.danchenko.courtmonitor.core.PublicCourtStatus
import ru.danchenko.courtmonitor.core.PersonalReadException
import ru.danchenko.courtmonitor.core.PersonalReadDiagnostic
import ru.danchenko.courtmonitor.core.PersonalReadKind
import ru.danchenko.courtmonitor.core.PersonalLanRecovery
import ru.danchenko.courtmonitor.core.PersonalReaderAccess
import ru.danchenko.courtmonitor.core.PersonalReaderCase
import ru.danchenko.courtmonitor.core.NativeCalendarHandoff
import ru.danchenko.courtmonitor.core.PersonalReaderDisplayPolicy
import ru.danchenko.courtmonitor.core.PersonalReaderPair
import ru.danchenko.courtmonitor.core.PersonalReaderProtocol
import ru.danchenko.courtmonitor.core.PersonalReaderRecord
import ru.danchenko.courtmonitor.core.PersonalReaderResult
import ru.danchenko.courtmonitor.core.PersonalReaderSnapshot
import ru.danchenko.courtmonitor.core.EncryptedPersonalLanSnapshotStore
import ru.danchenko.courtmonitor.core.PersonalLanOfflineSnapshot
import ru.danchenko.courtmonitor.core.PersonalLanOfflinePolicy
import ru.danchenko.courtmonitor.core.LocalRegistryController
import ru.danchenko.courtmonitor.core.EncryptedPersonalCalendarStore

/** Independent personal native UI. Local notes, events and records only; no remote writes or payments. */
class PersonalActivity:Activity() {
    private val worker=Executors.newSingleThreadExecutor()
    private val registryDocumentWorker=Executor{command->worker.execute{ synchronized(localRegistryDocumentGate){command.run()} }}
    private val main=Handler(Looper.getMainLooper())
    private val gate=Any()
    private var active=false
    private var epoch=0L
    private var savedStore:EncryptedPersonalReaderStore?=null // accessed only on worker
    private var snapshot:PersonalReaderSnapshot?=null // only currently verified live data
    private var offlineCopy:PersonalLanOfflineSnapshot?=null
    private var savedCopyStore:EncryptedPersonalLanSnapshotStore?=null // serial worker only
    private val copyPreferences by lazy{getSharedPreferences("personal-local-copy-consent",MODE_PRIVATE)}
    private val detailPreferences by lazy{getSharedPreferences("personal-public-detail-consent",MODE_PRIVATE)}
    private var highestCopyClock=0L
    @Volatile private var offlineBlocked=false // explicit rejection until successful reauthentication
    private val offlineExpiry=Runnable { if(isActive())render() }
    private var access:PersonalReaderAccess?=null
    private var paired=false
    private var loading=false
    private var message:String?=null
    private var tab=0
    private var query=""
    private var calendarMode=AgendaMode.WEEK
    private var calendarAnchor:LocalDate?=null
    // Keep the existing PC snapshots available alongside independent local data.
    private var caseLocal=false
    private var calendarLocal=true
    private var displayedLocalScreen=-1
    private var localStatus:TextView?=null
    private var registryHolder:LinearLayout?=null
    private var registryPanel:LocalRegistryPanel?=null
    private var documentFlow:LocalDocumentFlow?=null
    private var registryInitializing=false
    private var savedCalendar:EncryptedPersonalCalendarStore?=null // serial worker only
    private var calendarPanel:PersonalCalendarPanel?=null
    private var codeInput:EditText?=null
    private var detail:AlertDialog?=null
    private var pairingDialog:AlertDialog?=null
    private var localOnly=false
    private var scannerOpen=false
    private var pendingQr:String?=null
    private var pendingScanNotice:String?=null
    private var savedMonitor:EncryptedLocalMonitorStore?=null // same serial worker
    private var monitorState:LocalMonitorState?=null
    private var monitorBinding:String?=null // only current authenticated LAN snapshot
    private var monitorMessage:String?=null
    private var monitorRunning=false
    private var monitorSaving=false
    private var monitorGeneration=0L
    private var monitorSelection:AlertDialog?=null
    private val refreshTimer=Runnable { if(isActive() && tab!=3 && !loading) refresh() }
    private val lanRecovery=PersonalLanRecovery()
    private val lanRetryTimer=Runnable {
        if(isActive() && tab!=3 && !loading && !scannerOpen && pairingDialog==null) {
            lanRecovery.currentBinding(System.currentTimeMillis()/1000,SystemClock.elapsedRealtime())?.let{refresh(it)}
        }
    }
    private val moscow=ZoneId.of("Europe/Moscow")
    private val instantFormat=DateTimeFormatter.ofPattern("dd.MM.yyyy HH:mm",Locale("ru")).withZone(moscow)
    private val ui by lazy { CourtUi(this) }
    private val graphite:Int get()=ui.graphite
    private val brandLine:Int get()=ui.brandLine
    private val burgundy:Int get()=ui.accent
    private val canvas:Int get()=ui.canvas
    private val surface:Int get()=ui.surface
    private val ink:Int get()=ui.ink
    private val muted:Int get()=ui.muted
    private val line:Int get()=ui.line

    override fun onCreate(savedInstanceState:Bundle?) {
        val appearance=CourtAppearance.read(this)
        setTheme(appearance.theme(this))
        super.onCreate(savedInstanceState)
        // Preserve only navigation, never credentials, case text, notes or QR.
        tab=(savedInstanceState?.getInt("appearance-tab",0) ?: 0).coerceIn(0,3)
        caseLocal=savedInstanceState?.getBoolean("appearance-case-local",false) ?: false
        calendarLocal=savedInstanceState?.getBoolean("appearance-calendar-local",true) ?: true
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        WindowCompat.setDecorFitsSystemWindows(window,false)
        WindowCompat.getInsetsController(window,window.decorView).apply{
            isAppearanceLightStatusBars=appearance==CourtAppearance.FLUENT_LIGHT
            isAppearanceLightNavigationBars=appearance==CourtAppearance.FLUENT_LIGHT
        }
        render()
    }
    override fun onSaveInstanceState(outState:Bundle){
        outState.putInt("appearance-tab",tab)
        outState.putBoolean("appearance-case-local",caseLocal)
        outState.putBoolean("appearance-calendar-local",calendarLocal)
        super.onSaveInstanceState(outState)
    }
    override fun onResume() {
        super.onResume()
        synchronized(gate){active=true}
        loadLocalMonitor()
        if(pendingQr!=null || pendingScanNotice!=null) completeScanReturn()
        else if(!scannerOpen && tab!=3) refresh()
        documentFlow?.resume()
    }
    override fun onPause() {
        synchronized(gate){active=false;epoch++;monitorGeneration++}
        documentFlow?.pause()
        closeLocalPanels()
        monitorSelection?.dismiss();monitorSelection=null
        monitorState=null;monitorRunning=false;monitorSaving=false;monitorMessage=null
        main.removeCallbacks(refreshTimer)
        main.removeCallbacks(lanRetryTimer)
        codeInput?.text?.clear();query=""
        pairingDialog?.dismiss();pairingDialog=null
        hideData();offlineCopy=null;loading=false;message=null
        main.removeCallbacks(offlineExpiry)
        render()
        super.onPause()
    }
    override fun onDestroy() {
        synchronized(gate){active=false;epoch++;monitorGeneration++}
        documentFlow?.close();documentFlow=null
        closeLocalPanels()
        monitorSelection?.dismiss();monitorSelection=null
        pairingDialog?.dismiss();pairingDialog=null
        pendingQr=null;pendingScanNotice=null
        main.removeCallbacksAndMessages(null)
        lanRecovery.clear()
        // Confirmed local writes finish atomically; cancelled network work is bounded.
        worker.shutdown()
        super.onDestroy()
    }

    private fun store():EncryptedPersonalReaderStore =
        savedStore ?: personalStore(applicationContext).also { savedStore=it }
    private fun detailGranted(binding:String?):Boolean=binding!=null && runCatching{detailPreferences.getString("binding",null)==binding}.getOrDefault(false)
    private fun copyConsent():String?=copyPreferences.getString("binding",null)
    private fun copyGranted(binding:String?):Boolean=binding!=null && copyConsent()==binding
    private fun copyStore():EncryptedPersonalLanSnapshotStore = savedCopyStore ?: run {
        val (storage,cipher)=localSnapshotStorage(applicationContext)
        EncryptedPersonalLanSnapshotStore(storage,cipher).also{savedCopyStore=it}
    }
    private fun isActive()=synchronized(gate){active}
    private fun current(id:Long)=synchronized(gate){active && epoch==id}
    private fun hideData() {
        main.removeCallbacks(refreshTimer)
        main.removeCallbacks(lanRetryTimer)
        detail?.dismiss();detail=null
        snapshot=null;access=null;localOnly=false;monitorBinding=null
    }
    private fun liveCurrent(now:Long=System.currentTimeMillis()/1000)=
        access?.let{PersonalReaderDisplayPolicy.accessCurrent(it,now)}==true
    private fun copyCurrent(now:Long=System.currentTimeMillis()/1000):Boolean {
        if(offlineBlocked || now<highestCopyClock){offlineCopy=null;return false}
        highestCopyClock=now
        val copy=offlineCopy ?: return false
        if(!copyGranted(copy.binding) || !PersonalLanOfflinePolicy.current(copy,now)){offlineCopy=null;return false}
        return true
    }
    private fun visibleSnapshot(now:Long=System.currentTimeMillis()/1000):PersonalReaderSnapshot? =
        if(liveCurrent(now))snapshot else if(copyCurrent(now))offlineCopy?.snapshot else null
    private fun offlineNotice(now:Long=System.currentTimeMillis()/1000):String? =
        if(!liveCurrent(now) && copyCurrent(now))offlineCopy?.let{
            "Локальная копия · не проверена сейчас\nПоследняя синхронизация: "+epochText(it.syncedAt)+
                "\nДоступна до "+epochText(it.offlineUntil)
        } else null
    private fun scheduleCopyExpiry() {
        main.removeCallbacks(offlineExpiry)
        val now=System.currentTimeMillis()/1000
        val until=listOfNotNull(offlineCopy?.offlineUntil,access?.accessUntil).filter{it>now}.minOrNull() ?: return
        if(isActive())main.postDelayed(offlineExpiry,(until-now)*1000)
    }
    private fun begin(preservePersonal:Boolean=false):Long? {
        val id=synchronized(gate){if(!active)null else ++epoch} ?: return null
        main.removeCallbacks(refreshTimer)
        main.removeCallbacks(lanRetryTimer)
        if(!preservePersonal || (!localOnly && !copyCurrent()))hideData()
        loading=true;message=null
        render();return id
    }

    private fun refresh(retryBinding:String?=null) {
        val id=begin(preservePersonal=true) ?: return
        worker.execute {
            try {
                val record=store().load()
                if(record==null) {
                    try{copyStore().disconnect()}catch(_:Exception){}
                    main.post{if(current(id)){lanRecovery.clear();paired=false;offlineCopy=null;hideData();loading=false;render()}}
                    return@execute
                }
                val localPair=PersonalReaderPair.parse(record.code,BuildConfig.PERSONAL_ORIGIN)
                val binding=localPair.monitorBinding()
                if(retryBinding!=null && (binding!=retryBinding ||
                        lanRecovery.currentBinding(System.currentTimeMillis()/1000,SystemClock.elapsedRealtime())!=retryBinding)) {
                    main.post{if(current(id)){lanRecovery.clear();hideData();loading=false;render()}}
                    return@execute
                }
                val saved=if(offlineBlocked || !copyGranted(binding))null else binding?.let{
                    try{
                        val cached=copyStore().load(it,System.currentTimeMillis()/1000)
                        if(cached!=null && !detailGranted(binding)){
                            val stripped=cached.copy(snapshot=cached.snapshot.withoutDetails())
                            if(stripped!=cached)synchronized(gate){
                                if(active && epoch==id && copyGranted(binding) && !detailGranted(binding))
                                    try{copyStore().save(stripped)}catch(_:Exception){}
                            }
                            stripped
                        }else cached
                    }catch(_:Exception){null}
                }
                main.post { if(current(id)) {
                    if(saved!=null)offlineCopy=saved
                    else if(offlineBlocked || offlineCopy?.binding!=binding || !copyCurrent())offlineCopy=null
                    paired=true;render()
                } }
                loadRecord(id,record,false)
            } catch (_:Exception) {
                main.post { if(current(id)) {
                    lanRecovery.clear();paired=true;offlineCopy=null;hideData();loading=false;message="Не удалось прочитать защищённое подключение. Данные не показаны."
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
        if(requestCode==LocalDocumentFlow.REQUEST){documentFlow?.result(resultCode,data);return}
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
        val source=if(candidate.isLan)"Сеть Wi-Fi - ваш ПК" else "Сервер личной синхронизации"
        pairingDialog?.dismiss()
        val detailChoice=if(candidate.isLan)CheckBox(this).apply{
            text="Получать публичные реквизиты: вид и время заседания, зал, истцы, ответчики и ссылка. Только если разрешено на ПК."
            isChecked=false;setPadding(dp(16),dp(8),dp(16),dp(8));minimumHeight=dp(48)
            setTextColor(ink);typeface=ui.font()
        } else null
        val builder=AlertDialog.Builder(this).setTitle("Подключить телефон?")
            .setMessage("$source\nАдрес: $target\nПроверьте адрес на экране ПК. Разрешение только на чтение реестра и заседаний.")
            .setNegativeButton("Отмена",null)
            .setPositiveButton("Подключить"){_,_->if(isActive())pair(code,detailChoice?.isChecked==true)}
        detailChoice?.let{builder.setView(it)}
        val dialog=builder.create()
        pairingDialog=dialog
        dialog.setOnDismissListener{if(pairingDialog===dialog)pairingDialog=null}
        dialog.show()
    }

    private fun pair(text:String,publicDetails:Boolean=false) {
        codeInput?.text?.clear()
        val id=begin() ?: return
        worker.execute { loadRecord(id,PersonalReaderRecord(text,null),true,publicDetails) }
    }

    private fun loadRecord(id:Long,record:PersonalReaderRecord,replacement:Boolean,requestedDetails:Boolean=false) {
        if(!current(id))return
        var localRequest=false
        var attemptedBinding:String?=null
        try {
            val pair=PersonalReaderPair.parse(record.code,BuildConfig.PERSONAL_ORIGIN)
            localRequest=pair.isLan
            val previous=if(replacement)try {
                PersonalReaderProtocol.replacementCursor(pair,store().load(),BuildConfig.PERSONAL_ORIGIN)
            } catch(_:Exception){throw PersonalReadException(PersonalReadKind.INVALID_PAIR,PersonalReadDiagnostic.LOCAL_READ)} else record.cursor
            if(!current(id))return
            val binding=pair.monitorBinding()
            attemptedBinding=binding
            val allowedDetails=pair.isLan && (if(replacement)requestedDetails else detailGranted(binding))
            val result=PersonalReaderProtocol.fetch(pair,previous,publicDetails=allowedDetails)
            var acceptedResult=result
            var detailSaveFailed=false
            var local:LocalMonitorState?=null
            var newCopy:PersonalLanOfflineSnapshot?=null
            var copySaveFailed=false
            synchronized(gate) {
                if(!active || epoch!=id)return
                val now=System.currentTimeMillis()/1000
                if(!PersonalReaderDisplayPolicy.accessCurrent(result.access,now))
                    throw PersonalReadException(if(result.access.accessUntil<=now) PersonalReadKind.ACCESS_DENIED else PersonalReadKind.INVALID_RESPONSE)
                // A successfully authenticated replacement invalidates the old local selection.
                // On an ordinary PC outage the independent local opt-in remains intact.
                if(replacement) {
                    try {
                        local=monitorStore().loadCurrent()
                        if(local!=null && local?.binding!=binding) {
                            monitorStore().disconnect();local=null
                        }
                    }catch(_:Exception){throw PersonalReadException(PersonalReadKind.INVALID_PAIR,PersonalReadDiagnostic.LOCAL_SAVE)}
                } else {
                    try { local=monitorStore().loadCurrent() } catch(_:Exception) { }
                }
                if(binding!=null && local?.binding==binding && result.snapshot!=null) {
                    try {
                        local=local?.merge(result.snapshot!!)
                        local?.let{monitorStore().save(it)}
                    }catch(_:Exception){local=null}
                }
                // The authenticated cursor is committed before showing a snapshot.
                try {store().save(PersonalReaderRecord(result.pairingCode ?: record.code,result.cursor))}
                catch(_:Exception){throw PersonalReadException(PersonalReadKind.INVALID_PAIR,PersonalReadDiagnostic.LOCAL_SAVE)}
                if(replacement){
                    val editor=detailPreferences.edit()
                    if(allowedDetails && binding!=null)editor.putString("binding",binding) else editor.remove("binding")
                    if(!editor.commit()){acceptedResult=result.copy(snapshot=result.snapshot?.withoutDetails());detailSaveFailed=true}
                }
                // Save only after the new authenticated pairing/cursor is durable.
                // A failed new QR therefore cannot overwrite the previous copy.
                try {
                    // Temporary owner-test policy for :personal and the own-PC
                    // sidecar only. Commercial production LAN must negotiate
                    // an authenticated explicit retention grant before enabling.
                    if(replacement && !copyGranted(binding))copyPreferences.edit().remove("binding").commit()
                    newCopy=if(copyGranted(binding))PersonalLanOfflinePolicy.capture(pair,acceptedResult,now) else null
                    val captured=newCopy
                    if(captured!=null)copyStore().save(captured)
                    else if(replacement || copyGranted(binding))copyStore().disconnect()
                }catch(_:Exception){newCopy=null;copySaveFailed=true}
            }
            main.post { if(current(id)) {
                if(replacement || local!=null) monitorState=local
                offlineBlocked=false
                if(newCopy!=null || !copySaveFailed || offlineCopy?.binding!=binding)offlineCopy=newCopy
                accept(acceptedResult,binding,copySaveFailed)
                if(detailSaveFailed){message="Разрешение публичных реквизитов не сохранено; показаны основные сведения.";render()}
            } }
        } catch(error:Exception) {
            var removed=false
            val typed=error as? PersonalReadException
            val denied=typed?.kind==PersonalReadKind.ACCESS_DENIED &&
                (!localRequest || typed?.diagnostic==PersonalReadDiagnostic.LAN_SNAPSHOT_REJECTED)
            // Explicit HTTP rejection revokes the existing local copy. A
            // failed attempt to pair another device never revokes the old one.
            if(!replacement && denied) {
                synchronized(gate) {
                    if(active && epoch==id) {
                        offlineBlocked=true
                        copyPreferences.edit().remove("binding").commit()
                        detailPreferences.edit().remove("binding").commit()
                        try { copyStore().disconnect() } catch(_:Exception) { }
                        try { store().disconnect();removed=true } catch(_:Exception) { }
                    }
                }
            }
            main.post { if(current(id)) {
                if(!replacement)paired=!removed
                val retainLive=!replacement && localRequest && typed?.kind==PersonalReadKind.UNAVAILABLE && liveCurrent()
                if(!retainLive)hideData()
                loading=false
                if(!replacement && (denied || (typed?.kind!=PersonalReadKind.UNAVAILABLE &&
                    !(localRequest && typed?.kind==PersonalReadKind.ACCESS_DENIED))))offlineCopy=null
                val reason=typed?.message ?: PersonalReadKind.UNAVAILABLE.message
                message=if(replacement) reason+" Новое подключение не сохранено. Если повторяете подключение по Wi-Fi, получите новый QR. Данные скрыты."
                    else reason
                render()
                if(!replacement && localRequest && !denied && tab!=3 && !scannerOpen && pairingDialog==null) {
                    lanRecovery.nextDelay(attemptedBinding,typed?.kind,typed?.diagnostic,
                        System.currentTimeMillis()/1000,SystemClock.elapsedRealtime())?.let{main.postDelayed(lanRetryTimer,it)}
                } else lanRecovery.clear()
            } }
        }
    }
    private fun accept(result:PersonalReaderResult,binding:String?,copySaveFailed:Boolean=false) {
        val now=System.currentTimeMillis()/1000
        if(!PersonalReaderDisplayPolicy.accessCurrent(result.access,now)) {
            lanRecovery.clear();hideData();loading=false;message="Не удалось подтвердить актуальный доступ. Обновите статус.";render();return
        }
        highestCopyClock=now
        lanRecovery.authenticated(if(result.localOnly)binding else null,result.access,now,SystemClock.elapsedRealtime())
        paired=true;loading=false;message=if(copySaveFailed)"Локальная копия не сохранена. Доступны текущие сведения." else null
        snapshot=result.snapshot;access=result.access;localOnly=result.localOnly;monitorBinding=binding;render()
        val delay=(result.access.accessUntil-now-15).coerceIn(1,45)*1000
        if(tab!=3) {
            if(result.localOnly) {
                if(binding!=null && lanRecovery.currentBinding(now,SystemClock.elapsedRealtime())==binding)
                    main.postDelayed(lanRetryTimer,delay)
            } else main.postDelayed(refreshTimer,delay)
        }
    }
    private fun disconnect() {
        lanRecovery.clear()
        offlineBlocked=true;offlineCopy=null
        copyPreferences.edit().remove("binding").commit()
        detailPreferences.edit().remove("binding").commit()
        val id=begin() ?: return
        synchronized(gate){monitorGeneration++}
        monitorRunning=false;monitorState=null;offlineCopy=null
        worker.execute {
            var ok=true
            try{copyStore().disconnect()}catch(_:Exception){ok=false}
            try{monitorStore().disconnect()}catch(_:Exception){ok=false}
            try{store().disconnect()}catch(_:Exception){ok=false}
            main.post { if(current(id)) {
                paired=!ok;loading=false
                message=if(ok) "Локальный код удалён. Для отзыва серверного доступа используйте ПК."
                    else "Удаление ключа не подтверждено. Доступ скрыт; отзовите подключение на ПК."
                render()
            } }
        }
    }

    private fun dp(value:Int)=ui.dp(value)
    private fun vertical()=LinearLayout(this).apply { orientation=LinearLayout.VERTICAL }
    private fun horizontal()=LinearLayout(this).apply { orientation=LinearLayout.HORIZONTAL }
    private fun text(value:String,size:Float=15f,color:Int=ink,bold:Boolean=false)=TextView(this).apply {
        text=value;textSize=size;setTextColor(color)
        typeface=ui.font(bold)
    }
    private fun pad(view:View,h:Int=16,v:Int=12) { view.setPadding(dp(h),dp(v),dp(h),dp(v)) }
    private fun label(value:String):TextView=text(value,13f,muted).apply { pad(this) }
    private fun button(value:String,role:CourtUi.Action=CourtUi.Action.SECONDARY,action:()->Unit)=Button(this).apply {
        text=value;ui.style(this,role);setOnClickListener{action()}
        if(role!=CourtUi.Action.TAB)layoutParams=LinearLayout.LayoutParams(-1,-2).apply {
            setMargins(dp(12),dp(4),dp(12),dp(4))
        }
    }
    private fun epochText(value:Long)=instantFormat.format(Instant.ofEpochSecond(value))
    private fun hearing(raw:String):String? = CalendarAgenda.hearingLabel(raw)

    private fun showCaseDetail(c:PersonalReaderCase) {
        // A detached ListView row must not revive data after the access lease.
        val now=System.currentTimeMillis()/1000
        val currentSnapshot=visibleSnapshot(now)
        if(!isActive() || currentSnapshot==null) {
            hideData();loading=false;message="Не удалось подтвердить актуальный доступ. Обновите статус.";render();return
        }
        if(currentSnapshot.cases.none{it===c})return
        detail?.dismiss()
        val notice=listOfNotNull(CalendarAgenda.BASIS_NOTICE,CalendarAgenda.snapshotNotice(currentSnapshot,now),offlineNotice(now))
            .joinToString("\n")
        val allowed={isActive() && visibleSnapshot()?.cases?.any{fresh->fresh===c ||
            (c.caseRef!=null && fresh.caseRef==c.caseRef && fresh.publicUrl==c.publicUrl && fresh.uid==c.uid)}==true}
        val outbound=NativeCalendarHandoff.publicHearing(c)
        // Unlike display-only offline copy, transfer outside the app needs a live
        // current authenticated snapshot and exactly the same observed case row.
        val exportAllowed={
            val stamp=System.currentTimeMillis()/1000
            isActive() && liveCurrent(stamp) && visibleSnapshot(stamp)?.let{fresh->
                !ru.danchenko.courtmonitor.core.PersonalReaderDisplayPolicy.snapshotStale(fresh,stamp) &&
                    fresh.cases.any{it==c}
            }==true
        }
        val calendarExport:(()->Unit)?=if(outbound!=null && exportAllowed()){{
            if(exportAllowed()) {
                detail?.dismiss()
                val confirm=NativeCalendarEditor.confirm(this,outbound,notice,exportAllowed){
                    message="Редактор календаря недоступен или сведения изменились.";render()
                }
                detail=confirm
                confirm.setOnDismissListener{if(detail===confirm)detail=null}
                confirm.show();confirm.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
            }
        }}else null
        val dialog=PersonalPublicDetailView.create(this,c,notice,allowed,
            {message="Официальная карточка недоступна или разрешение изменилось.";render()},calendarExport=calendarExport)
        detail=dialog
        dialog.setOnDismissListener{if(detail===dialog)detail=null}
        dialog.show();dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }

    private fun status():String {
        val values=mutableListOf<String>()
        if(loading)values.add("Проверяем доступ и снимок")
        message?.let{values.add(it)}
        access?.let { values.add("Доступ подтверждён: "+epochText(it.checkedAt)) }
        visibleSnapshot()?.let{values.add(CalendarAgenda.snapshotNotice(it,System.currentTimeMillis()/1000))}
        offlineNotice()?.let{values.add(it)}
        if(access!=null && snapshot==null)values.add("Компьютер пока не передал снимок. Это не означает отсутствия дел.")
        if(access==null&&!loading && !copyCurrent())values.add("Подтверждённого доступа к ПК нет. Обновите подключение.")
        if(access!=null && snapshot==null)values.add("Отсутствие снимка не подтверждает работу мониторинга.")
        return values.joinToString("\n")
    }

    private fun desiredLocalScreen():Int = when {
        !isActive()->-1
        tab==0 && caseLocal->0
        tab==1 && calendarLocal->1
        else->-1
    }

    private fun closeLocalPanels() {
        registryPanel?.hidePanel()
        calendarPanel?.close()
        displayedLocalScreen=-1;localStatus=null;registryHolder=null
    }

    private fun registryPc():RegistryPcView? {
        // Import/link/reconcile require a live current authenticated binding;
        // the explicitly permitted offline copy remains display-only.
        if(!isActive() || !liveCurrent())return null
        val binding=monitorBinding ?: return null
        val data=snapshot ?: return null
        val grant=access ?: return null
        return RegistryPcView(binding,data,grant)
    }

    private fun refreshLocalPanels() {
        if(displayedLocalScreen==0)registryPanel?.refreshAuthorization()
        if(displayedLocalScreen==1)calendarPanel?.refreshHearings()
    }

    private fun attachRegistry(holder:LinearLayout) {
        val panel=registryPanel
        if(panel!=null) {
            (panel.parent as? ViewGroup)?.removeView(panel)
            holder.removeAllViews();holder.addView(panel,LinearLayout.LayoutParams(-1,-1))
            panel.openPanel();return
        }
        holder.removeAllViews();holder.addView(label("Читаем защищённый локальный реестр…"))
        if(registryInitializing)return
        registryInitializing=true
        try {
            registryDocumentWorker.execute {
                val opened=runCatching{localRegistryStore(applicationContext)}
                main.post {
                    registryInitializing=false
                    if(isDestroyed)return@post
                    opened.onSuccess{store->
                        val controller=LocalRegistryController(store,registryDocumentWorker){action->main.post{action()}}
                        val vault={localDocumentVault(applicationContext,store)}
                        val docs=LocalDocumentController(vault,registryDocumentWorker){action->
                            if(!main.post{action()})throw IllegalStateException("UI unavailable")
                        }
                        val flow=LocalDocumentFlow(this,docs,worker,{active->main.post{active()}},{desiredLocalScreen()==0})
                        documentFlow=flow
                        registryPanel=LocalRegistryPanel(this,controller,::registryPc,flow::open,
                            {caseId->require(!vault().hasStoredEntries(caseId)){"Local documents block case deletion"}},registryDocumentWorker,worker)
                    }
                    val target=registryHolder
                    if(desiredLocalScreen()==0 && target!=null){
                        if(opened.isSuccess)attachRegistry(target)
                        else {
                            target.removeAllViews();target.addView(label("Локальное хранилище недоступно. Данные не заменены."))
                            target.addView(button("Повторить"){attachRegistry(target)})
                        }
                    }
                }
            }
        }catch(_:Exception){registryInitializing=false;holder.removeAllViews();holder.addView(label("Локальное хранилище недоступно."))}
    }

    private fun localCalendar():View {
        val panel=calendarPanel ?: PersonalCalendarPanel(this,worker,
            store={savedCalendar ?: localCalendarStore(applicationContext).also{savedCalendar=it}},
            active={desiredLocalScreen()==1},
            imported={
                val now=System.currentTimeMillis()/1000
                val data=visibleSnapshot(now)
                val note=if(data==null)"Нет доступного снимка судебных заседаний."
                    else offlineNotice(now) ?: CalendarAgenda.snapshotNotice(data,now)
                CalendarImportedView(data?.cases.orEmpty(),note)
            },openImported=::showCaseDetail,loadLocal={IndependentMonitorRuntime.calendar(applicationContext)}).also{calendarPanel=it}
        (panel.root.parent as? ViewGroup)?.removeView(panel.root)
        panel.open();return panel.root
    }

    private fun render() {
        // A foreground click after the access lease expires must not re-render data.
        val now=System.currentTimeMillis()/1000
        if(access!=null && !liveCurrent(now)) {
            detail?.dismiss();detail=null
            snapshot=null;access=null;localOnly=false;monitorBinding=null
            if(!loading && message==null)message="Актуальное подключение к ПК не подтверждено."
        }
        val hadCopy=offlineCopy!=null
        if(hadCopy && !copyCurrent(now) && !liveCurrent(now)) {
            detail?.dismiss();detail=null
            if(!loading)message="Срок доступа к локальной копии истёк. Подключитесь к ПК, чтобы получить сведения снова."
        }
        val localScreen=desiredLocalScreen()
        // A periodic lease refresh must not detach a local panel or dismiss a
        // local editor. Only update its access-dependent information in place.
        if(localScreen>=0 && displayedLocalScreen==localScreen && localStatus!=null) {
            localStatus?.text=status();refreshLocalPanels();scheduleCopyExpiry();return
        }
        if(displayedLocalScreen>=0){
            if(localScreen!=0)documentFlow?.close()
            closeLocalPanels()
        }
        val draft=if(isActive() && tab==2)codeInput?.text?.toString().orEmpty() else ""
        codeInput=null
        val root=vertical().apply { setBackgroundColor(canvas) }
        val header=vertical().apply { setBackgroundColor(ui.header);pad(this,16,10) }
        header.addView(text("CourtMonitor",12f,ui.headerBrand,true))
        val title=when(tab){0->if(caseLocal)"Мой реестр дел" else "Реестр дел с ПК";1->if(calendarLocal)"Мой календарь" else "Календарь заседаний";2->"Личный аккаунт";else->"Мониторинг"}
        header.addView(text(title,22f,ui.headerInk,true))
        header.addView(text(if(tab==3)"Личная проверка · открытые карточки судов" else if(localScreen>=0)"Личные записи на телефоне · ПК не изменяется" else "Личный просмотр · данные с компьютера",13f,ui.headerMuted))
        root.addView(header)
        root.addView(View(this).apply{setBackgroundColor(if(ui.fluent)line else brandLine)},LinearLayout.LayoutParams(-1,dp(if(ui.fluent)1 else 3)))
        val statusText=text(status(),13f,muted)
        val bar=ui.status(statusText)
        if(tab!=3)root.addView(bar)
        if(tab==0 || tab==1){
            val toggles=horizontal().apply{setBackgroundColor(surface)}
            val isLocal=if(tab==0)caseLocal else calendarLocal
            val localName=if(tab==0)"Мой реестр" else "Мой календарь"
            val pcName=if(tab==0)"Реестр ПК" else "Заседания ПК"
            listOf(true to localName,false to pcName).forEach{(local,name)->
                toggles.addView(button(name,CourtUi.Action.TAB){
                    if(tab==0)caseLocal=local else calendarLocal=local
                    query="";render()
                }.apply{isSelected=isLocal==local},LinearLayout.LayoutParams(0,-2,1f))
            }
            root.addView(toggles)
        }
        displayedLocalScreen=localScreen;localStatus=if(localScreen>=0)statusText else null
        val content=when {
            localScreen==0->vertical().also{registryHolder=it;attachRegistry(it)}
            localScreen==1->localCalendar()
            !isActive() && ((tab==0 && caseLocal)||(tab==1 && calendarLocal))->vertical()
            tab==3->monitors()
            tab==2->account(draft)
            tab==1->calendar()
            else->cases()
        }
        root.addView(content,LinearLayout.LayoutParams(-1,0,1f))
        val navigation=horizontal().apply { setBackgroundColor(surface) }
        listOf("Дела","Календарь","Аккаунт","Проверка").forEachIndexed { index,name ->
            val b=button(name,CourtUi.Action.TAB){
                val leavingMonitor=tab==3 && index!=3
                codeInput?.text?.clear();query="";tab=index
                if(tab==3){main.removeCallbacks(refreshTimer);main.removeCallbacks(lanRetryTimer)}
                if(leavingMonitor && monitorRunning) {
                    synchronized(gate){monitorGeneration++}
                    monitorRunning=false;loadLocalMonitor()
                }
                render()
                if(leavingMonitor && !loading)refresh()
            }.apply { minHeight=dp(56);minimumHeight=dp(56) }
            b.isSelected=tab==index
            navigation.addView(b,LinearLayout.LayoutParams(0,-2,1f))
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
        scheduleCopyExpiry()
    }

    // The autonomous mode is intentionally separate from temporary PC leases.
    // The first version runs only a user-initiated foreground session.
    private fun monitorStore():EncryptedLocalMonitorStore =
        savedMonitor ?: localMonitorStore(applicationContext).also{savedMonitor=it}

    private fun localRunCurrent(id:Long)=synchronized(gate){active && monitorGeneration==id}
    private fun loadLocalMonitor() {
        val id=synchronized(gate){++monitorGeneration}
        worker.execute {
            try {
                val state=monitorStore().loadCurrent()
                main.post { if(localRunCurrent(id)){monitorState=state;if(tab==3)render()} }
            }catch(_:Exception) {
                main.post { if(localRunCurrent(id)){
                    monitorState=null;monitorMessage="Не удалось прочитать защищённый список. Проверки не запущены."
                    if(tab==3)render()
                } }
            }
        }
    }

    private fun mutateMonitor(wipe:Boolean=false,change:(LocalMonitorState?)->LocalMonitorState?) {
        if(!isActive() || monitorSaving)return
        // Cancels the remainder of an active manual session immediately; an
        // in-flight bounded HTTP operation may finish, but cannot commit.
        val id=synchronized(gate){++monitorGeneration}
        monitorRunning=false;monitorSaving=true;monitorMessage="Сохраняем настройки…";render()
        worker.execute {
            try {
                val store=monitorStore()
                val updated=if(wipe)null else change(store.loadCurrent())
                if(updated==null)store.disconnect() else store.save(updated)
                main.post { if(localRunCurrent(id)){
                    monitorState=updated;monitorSaving=false;monitorMessage=null;render()
                } }
            }catch(_:Exception) {
                main.post { if(localRunCurrent(id)){
                    monitorSaving=false;monitorState=null
                    monitorMessage="Сохранение не подтверждено. Проверки остановлены. Откройте раздел заново."
                    render()
                } }
            }
        }
    }

    private fun chooseMonitorCases() {
        if(!isActive() || monitorRunning || monitorSaving || loading)return
        val now=System.currentTimeMillis()/1000
        val currentSnapshot=snapshot
        val binding=monitorBinding
        val prior=monitorState
        if(currentSnapshot==null || binding==null || access?.let{PersonalReaderDisplayPolicy.accessCurrent(it,now)}!=true) {
            monitorMessage="Получите подтверждённый список дел с ПК. Сохранённые дела можно проверять без ПК."
            render();return
        }
        // Only explicit selection from authenticated LAN snapshots; unsupported
        // court providers are not silently included in a successful run.
        val fresh=currentSnapshot.cases.filter{PublicCourtMonitor.support(it) && it.caseRef!=null}
        if(fresh.groupingBy{it.caseRef}.eachCount().any{it.value!=1}) {
            monitorMessage="В списке ПК есть неоднозначные идентификаторы. Выбор остановлен."
            render();return
        }
        val old=prior?.takeIf{it.binding==binding}?.entries.orEmpty()
        val byRef=linkedMapOf<String,PersonalReaderCase>()
        old.forEach { entry ->
            val ref=entry.case.caseRef
            if(ref!=null && !entry.identityConflict && PublicCourtMonitor.support(entry.case))byRef[ref]=entry.case
        }
        fresh.forEach{byRef[it.caseRef!!]=it}
        val options=byRef.values.toList()
        if(options.isEmpty()){
            monitorMessage="Нет дел с проверяемыми открытыми карточками поддерживаемых судов."
            render();return
        }
        val unsupported=currentSnapshot.cases.size-fresh.size
        val oldByRef=old.associateBy{it.case.caseRef}
        fun conflict(c:PersonalReaderCase):Boolean=oldByRef[c.caseRef]?.let{
            it.identityConflict || it.case.publicUrl!=c.publicUrl || it.case.uid!=c.uid
        } ?: false
        val selected=BooleanArray(options.size){options[it].caseRef in oldByRef && !conflict(options[it])}
        val names=options.map{"№ "+it.number+" · "+it.courtName+
            if(conflict(it))" · изменились реквизиты, проверьте перед выбором" else ""}.toTypedArray()
        val dialog=AlertDialog.Builder(this).setTitle("Выберите дела для проверки")
            .setMultiChoiceItems(names,selected){_,index,checked->selected[index]=checked}
            .setNeutralButton("Выбрать все",null)
            .setNegativeButton("Отмена",null)
            .setPositiveButton("Сохранить"){_,_->
                if(!isActive() || monitorBinding!=binding ||
                    access?.let{PersonalReaderDisplayPolicy.accessCurrent(it,System.currentTimeMillis()/1000)}!=true) {
                    monitorMessage="Доступ к списку ПК истёк. Получите его снова и повторите выбор.";render();return@setPositiveButton
                }
                val cases=options.filterIndexed{index,_->selected[index]}
                mutateMonitor { saved ->
                    val base=saved?.takeIf{it.binding==binding} ?: LocalMonitorState(binding)
                    base.select(cases,currentSnapshot.generated,base.enabled && cases.isNotEmpty(),base.intervalMinutes)
                }
            }.create()
        monitorSelection=dialog
        dialog.setOnDismissListener{if(monitorSelection===dialog)monitorSelection=null}
        dialog.show()
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        dialog.getButton(AlertDialog.BUTTON_NEUTRAL).setOnClickListener {
            // Bulk action never silently accepts a changed case identity.
            for(index in selected.indices)if(!conflict(options[index])) {
                selected[index]=true;dialog.listView.setItemChecked(index,true)
            }
        }
        if(unsupported>0)monitorMessage="Недоступно для мобильной проверки: $unsupported (источник или идентификатор не поддерживается)."
    }

    private fun toggleMonitor(enable:Boolean) {
        if(!enable){mutateMonitor{it?.copy(enabled=false)};return}
        if(monitorState?.entries.isNullOrEmpty())return
        AlertDialog.Builder(this).setTitle("Включить автономную проверку?")
            .setMessage("Телефон сможет проверять выбранные открытые карточки напрямую у судов, даже без ПК. Программа не входит в личные кабинеты и не отправляет документы. Запуск проверки вручную; фоновое расписание пока не поддерживается.")
            .setNegativeButton("Отмена",null)
            .setPositiveButton("Включить"){_,_->if(isActive())mutateMonitor{
                if(it==null || it.entries.isEmpty())throw IllegalStateException()
                it.copy(enabled=true)
            }}.show()
    }

    private fun monitorError(status:PublicCourtStatus)=when(status) {
        PublicCourtStatus.UNSUPPORTED -> "Источник не поддерживается"
        PublicCourtStatus.MANUAL_REQUIRED -> "Нужна ручная проверка сайта суда"
        PublicCourtStatus.UNAVAILABLE -> "Сайт недоступен"
        PublicCourtStatus.IDENTITY_MISMATCH -> "Не совпали данные карточки дела"
        PublicCourtStatus.PARTIAL -> "Неполные данные; сохранён последний достоверный результат"
        else -> "Результат не подтверждён"
    }

    private fun runLocalMonitor() {
        val state=monitorState ?: return
        if(!isActive() || !state.enabled || monitorRunning || monitorSaving)return
        val id=synchronized(gate){++monitorGeneration}
        val total=state.entries.size
        monitorRunning=true;monitorMessage="Начинаем проверку $total дел…";render()
        worker.execute {
            try {
                val store=monitorStore()
                var saved=store.loadCurrent() ?: throw IllegalStateException()
                if(!saved.enabled || saved.binding!=state.binding)throw IllegalStateException()
                var verified=0;var changes=0;var failed=0
                val entries=saved.entries
                for((index,entry) in entries.withIndex()) {
                    if(!localRunCurrent(id))return@execute
                    val ref=entry.case.caseRef ?: throw IllegalStateException()
                    val time=System.currentTimeMillis()/1000
                    // A changed identity needs explicit reselection; no request.
                    var requestFailed=false
                    val result=if(!entry.identityConflict && PublicCourtMonitor.support(entry.case))
                        try { PublicCourtMonitor.check(entry.case,entry.observation) }
                        catch(_:Exception){requestFailed=true;null} else null
                    synchronized(gate) {
                        if(!active || monitorGeneration!=id)return@execute
                        val observation=result?.observation
                        if(result!=null && observation!=null &&
                            (result.status==PublicCourtStatus.VERIFIED || result.status==PublicCourtStatus.UNCHANGED)) {
                            saved=saved.observed(observation,result.changed);verified++
                            if(result.changed)changes++
                        } else {
                            val reason=if(entry.identityConflict)"Изменились реквизиты дела: выберите заново"
                                else if(requestFailed)"Проверка сайта не завершена"
                                else if(result==null)"Источник не поддерживается" else monitorError(result.status)
                            saved=saved.failed(ref,reason,time);failed++
                        }
                        store.save(saved)
                    }
                    // Do not rebuild a large screen on every single response.
                    if((index+1)%5==0 || index==entries.lastIndex) {
                        val interim=saved
                        val progress="Проверено "+(index+1)+"/"+entries.size+
                            ": подтверждено $verified, изменений $changes, не подтверждено $failed."
                        main.post { if(localRunCurrent(id)){
                            monitorState=interim;monitorMessage=progress;if(tab==3)render()
                        } }
                    }
                    // Sequential, polite public requests, no retry storm.
                    if(index<entries.lastIndex && localRunCurrent(id))Thread.sleep(1000)
                }
                val finalState=saved
                val summary="Завершено: подтверждено $verified, изменений $changes, не подтверждено $failed."
                main.post { if(localRunCurrent(id)){
                    monitorState=finalState;monitorRunning=false;monitorMessage=summary;render()
                } }
            }catch(_:Exception) {
                main.post { if(localRunCurrent(id)){
                    monitorRunning=false;monitorMessage="Проверка прервана. Сохранённые результаты не удалены.";render()
                } }
            }
        }
    }

    private fun monitors():View {
        val box=vertical()
        val state=monitorState
        val enabled=state?.enabled==true
        val controls=vertical().apply{setBackgroundColor(surface);pad(this,12,8)}
        controls.addView(text(if(enabled)"Включён · ручной запуск" else "Выключен",17f,ink,true))
        controls.addView(label("Список сохраняется на телефоне. Сейчас доступна ручная проверка поддерживаемых открытых карточек; без входа в суд и без фонового расхода батареи."))
        controls.addView(button(if(enabled)"Выключить мониторинг" else "Включить мониторинг"){
            toggleMonitor(!enabled)
        }.apply{isEnabled=!monitorSaving && !state?.entries.isNullOrEmpty()})
        controls.addView(button("Получить список с ПК"){refresh()}
            .apply{isEnabled=!loading&&!monitorRunning&&!monitorSaving})
        controls.addView(button("Выбрать дела"){chooseMonitorCases()}
            .apply{isEnabled=!loading&&!monitorRunning&&!monitorSaving&&monitorBinding!=null&&snapshot!=null})
        snapshot?.let { current ->
            val unsupported=current.cases.count{!PublicCourtMonitor.support(it) || it.caseRef==null}
            if(unsupported>0)controls.addView(label("Недоступно для мобильной проверки: $unsupported из списка ПК. Неподдерживаемые источники не считаются проверенными."))
        }
        if(loading)controls.addView(label("Получаем список с ПК…"))
        if(message!=null && !loading)controls.addView(label(message!!))
        controls.addView(button("Проверить сейчас",CourtUi.Action.PRIMARY){runLocalMonitor()}
            .apply{isEnabled=enabled&&!monitorSaving&&!monitorRunning&&!state?.entries.isNullOrEmpty()})
        if(monitorRunning)controls.addView(button("Остановить текущую проверку",CourtUi.Action.DANGER){
            synchronized(gate){monitorGeneration++}
            monitorRunning=false;monitorMessage="Остановлено. Последние сохранённые результаты остаются.";loadLocalMonitor();render()
        })
        monitorMessage?.let{controls.addView(label(it))}
        controls.addView(label("Выбрано дел: "+(state?.entries?.size ?: 0)+". Судебные события из последней успешной проверки не заменяются ошибками."))
        if(state!=null || monitorMessage?.contains("защищённый список")==true)controls.addView(button("Удалить сохранённый список",CourtUi.Action.DANGER){
            AlertDialog.Builder(this).setTitle("Удалить локальный список?")
                .setMessage("Будут удалены выбранные дела и результаты автономной проверки на этом телефоне. Данные на ПК не изменятся.")
                .setNegativeButton("Отмена",null)
                .setPositiveButton("Удалить"){_,_->if(isActive())mutateMonitor(wipe=true){null}}.show()
        }.apply{isEnabled=!monitorSaving})
        val list=ListView(this).apply {divider=ColorDrawable(line);dividerHeight=dp(1);setBackgroundColor(surface)}
        // A single scrolling list keeps the controls reachable on small screens
        // and recycles case rows even with hundreds of selected matters.
        list.addHeaderView(controls,null,false)
        list.adapter=MonitorAdapter(state?.entries.orEmpty())
        box.addView(list,LinearLayout.LayoutParams(-1,0,1f))
        return box
    }

    private inner class MonitorAdapter(private val items:List<LocalMonitorEntry>):BaseAdapter() {
        override fun getCount()=items.size
        override fun getItem(position:Int)=items[position]
        override fun getItemId(position:Int)=position.toLong()
        override fun areAllItemsEnabled()=false
        override fun isEnabled(position:Int)=false
        override fun getView(position:Int,convertView:View?,parent:ViewGroup?):View {
            val row=convertView as? LinearLayout ?: vertical().apply {
                pad(this);setBackgroundColor(surface)
                addView(text("",16f,ink,true)); addView(text("",14f,muted));addView(text("",13f,burgundy,true));addView(text("",13f,muted))
            }
            val item=getItem(position)
            val observation=item.observation
            (row.getChildAt(0) as TextView).text="№ "+item.case.number
            (row.getChildAt(1) as TextView).text=item.case.courtName
            val stateLabel=row.getChildAt(2) as TextView
            stateLabel.setTextColor(if(item.identityConflict || item.lastError!=null || item.lastChanged)burgundy else if(observation!=null)ink else muted)
            stateLabel.text=when {
                item.identityConflict -> "Сопоставление требует проверки"
                item.lastError!=null -> item.lastError
                observation!=null -> (if(item.lastChanged)"Выявлены изменения: " else "Подтверждена проверка: ")+epochText(observation.checkedAt)
                else -> "Ещё не проверено"
            }
            (row.getChildAt(3) as TextView).text=listOfNotNull(
                if(item.lastAttempt>0)"Последняя попытка: "+epochText(item.lastAttempt) else null,
                observation?.status?.takeIf{it.isNotBlank()},
                observation?.result?.takeIf{it.isNotBlank()},
                hearing(item.effectiveCase().nextHearing)?.let{
                    (if(observation!=null)"Последние подтверждённые сведения: " else "Сведения с ПК: ")+it
                }).joinToString("\n")
            return row
        }
    }

    private fun cases():View {
        val box=vertical()
        val search=EditText(this).apply {
            hint="Номер дела или суд";setTextColor(ink);setHintTextColor(muted);setSingleLine(true)
            setText(query);isSaveEnabled=false;importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO
            imeOptions=imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING;ui.field(this)
        }
        box.addView(text("Поиск по номеру или суду",13f,muted,true).apply{pad(this,16,6)})
        box.addView(search,LinearLayout.LayoutParams(-1,-2).apply{setMargins(dp(12),0,dp(12),dp(4))})
        box.addView(button("Обновить"){refresh()})
        val confirmed=visibleSnapshot()
        val data=confirmed?.cases.orEmpty()
        if(confirmed==null) {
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
        val data=visibleSnapshot()?.cases
        val available=data!=null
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
            imeOptions=imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING;ui.field(this)
        }
        box.addView(text("Поиск заседания по номеру или суду",13f,muted,true).apply{pad(this,16,6)})
        box.addView(search,LinearLayout.LayoutParams(-1,-2).apply{setMargins(dp(12),0,dp(12),dp(4))})
        val modes=horizontal().apply { setBackgroundColor(surface) }
        lateinit var modeButton:Button
        modeButton=button(calendarMode.title+" ▾"){
            ui.menu(modeButton,AgendaMode.values().map{CourtUi.MenuOption(it.ordinal,it.title)},calendarMode.ordinal){id->
                if(isActive()){calendarMode=AgendaMode.values()[id];calendarAnchor=anchor;render()}
            }
        }.apply{contentDescription="Режим календаря: "+calendarMode.title+". Открыть список"}
        modes.addView(modeButton,LinearLayout.LayoutParams(0,-2,1f))
        modes.addView(button("Сегодня"){calendarMode=AgendaMode.DAY;calendarAnchor=today;render()},LinearLayout.LayoutParams(0,-2,1f))
        box.addView(modes)
        val period=horizontal().apply { gravity=Gravity.CENTER_VERTICAL;setBackgroundColor(surface) }
        if(calendarMode!=AgendaMode.UPCOMING) {
            period.addView(button("‹"){
                calendarAnchor=CalendarAgenda.shift(calendarMode,anchor,-1);render()
            }.apply{contentDescription="Предыдущий период";minimumWidth=0;minWidth=0},
                LinearLayout.LayoutParams(dp(48),-2))
        }
        val heading=text(CalendarAgenda.periodLabel(calendarMode,anchor,today),14f,ink,true)
            .apply{gravity=Gravity.CENTER;setPadding(dp(3),0,dp(3),0)}
        period.addView(heading,LinearLayout.LayoutParams(0,-2,1f))
        if(calendarMode!=AgendaMode.UPCOMING) {
            period.addView(button("›"){
                calendarAnchor=CalendarAgenda.shift(calendarMode,anchor,1);render()
            }.apply{contentDescription="Следующий период";minimumWidth=0;minWidth=0},
                LinearLayout.LayoutParams(dp(48),-2))
        }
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
        val grid=vertical().apply { minimumWidth=dp(350) }
        if(calendarMode==AgendaMode.WEEK || calendarMode==AgendaMode.MONTH)header.addView(android.widget.HorizontalScrollView(this).apply {
            isFillViewport=true
            addView(grid,android.widget.FrameLayout.LayoutParams(-2,-2))
        })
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
                val label=text(title,12f,muted,true).apply{gravity=Gravity.CENTER;minimumHeight=dp(27)}
                weekdays.addView(label,LinearLayout.LayoutParams(0,-2,1f))
            }
            grid.addView(weekdays)
            weeks.forEach { week ->
                val row=horizontal()
                week.forEach { _ ->
                    val day=text("",14f,ink).apply {
                        gravity=Gravity.CENTER;isClickable=true;isFocusable=true;minimumHeight=dp(48)
                    }
                    val params=LinearLayout.LayoutParams(0,-2,1f).apply {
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
                day.typeface=ui.font(cell.count>0 || isToday)
                day.isSelected=selected
                day.setBackgroundColor(if(selected)ui.primary else if(isToday)canvas else surface)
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
                    pad(this,12,8);setBackgroundColor(canvas);typeface=ui.font(true)
                }).apply { text=CalendarAgenda.groupTitle(row.date,today) }
                is AgendaRow.Item -> {
                    val cell=convertView as? LinearLayout ?: vertical().apply {
                        pad(this,12,10);minimumHeight=dp(48);setBackgroundColor(surface)
                        addView(text("",14f,burgundy,true));addView(text("",16f,ink,true));addView(text("",13f,muted))
                    }
                    val entry=row.entry
                    (cell.getChildAt(0) as TextView).text=ru.danchenko.courtmonitor.core.PersonalCaseDetailPresentation.hearingTypeLabel(entry.case.details)+" · "+entry.slot.timeLabel()
                    (cell.getChildAt(1) as TextView).text="№ "+entry.case.number.ifEmpty{"не указан"}
                    (cell.getChildAt(2) as TextView).text=listOf(entry.case.courtName,entry.case.instance,
                        ru.danchenko.courtmonitor.core.PersonalCaseDetailPresentation.hearingRoomLabel(entry.case.details).orEmpty())
                        .filter{it.isNotEmpty()}.joinToString(" · ")
                    cell
                }
            }
    }

    private fun enableLocalCopy() {
        val binding=monitorBinding
        if(!localOnly || !liveCurrent() || binding==null || snapshot==null || loading)return
        AlertDialog.Builder(this).setTitle("Сохранять локальную копию?")
            .setMessage("Для вашего личного ПК: зашифрованная копия выбранного реестра и разрешённых публичных реквизитов на этом телефоне, максимум до разрешённого ПК срока (до двух часов). Без ПК сведения не обновляются. Это не продление доступа. При отключении телефона или отказе ПК копия удаляется.")
            .setNegativeButton("Отмена",null)
            .setPositiveButton("Включить"){_,_->
                if(isActive() && localOnly && liveCurrent() && monitorBinding==binding) {
                    if(copyPreferences.edit().putString("binding",binding).commit())refresh()
                    else {message="Не удалось сохранить разрешение на локальную копию.";render()}
                }
            }.show()
    }

    private fun disableLocalCopy() {
        if(!isActive())return
        offlineCopy=null
        val changed=copyPreferences.edit().remove("binding").commit()
        if(!changed)offlineBlocked=true
        val id=synchronized(gate){epoch}
        worker.execute {
            val deleted=try{copyStore().disconnect();true}catch(_:Exception){false}
            main.post{if(current(id)){
                message=if(changed && deleted)"Хранение локальной копии выключено."
                    else "Удаление локальной копии не подтверждено. Отключите телефон."
                render()
            }}
        }
        render()
    }

    private fun togglePublicDetails(binding:String,enable:Boolean){
        if(!isActive()||loading || binding!=(monitorBinding ?: offlineCopy?.binding))return
        fun save(){
            if(!isActive()||binding!=(monitorBinding ?: offlineCopy?.binding))return
            val editor=detailPreferences.edit()
            if(enable)editor.putString("binding",binding) else editor.remove("binding")
            if(!editor.commit()){message="Не удалось сохранить разрешение публичных реквизитов.";render();return}
            if(!enable){
                detail?.dismiss();detail=null
                snapshot=snapshot?.withoutDetails()
                offlineCopy=offlineCopy?.let{it.copy(snapshot=it.snapshot.withoutDetails())}
            }
            refresh()
        }
        if(!enable){save();return}
        val dialog=AlertDialog.Builder(this).setTitle("Получать публичные реквизиты?")
            .setMessage("Только от доверенного ПК по локальной защищённой связи, если на нём разрешена передача. Вид, дата, время, зал, имена истцов и ответчиков из публичной карточки, официальная ссылка. Если включено хранение локальной копии, реквизиты входят в её зашифрованный снимок. Никаких документов, частных заметок или контактов.")
            .setNegativeButton("Отмена",null).setPositiveButton("Разрешить"){_,_->save()}.create()
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE);dialog.show();dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }
    private fun chooseAppearance(){
        val modes=CourtAppearance.values();val current=CourtAppearance.read(this)
        val dialog=AlertDialog.Builder(this).setTitle("Оформление CourtMonitor")
            .setSingleChoiceItems(modes.map{it.title}.toTypedArray(),current.ordinal){d,index->
                val selected=modes[index];d.dismiss()
                if(selected!=current){CourtAppearance.write(this,selected);recreate()}
            }.setNegativeButton("Закрыть",null).create()
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        dialog.show();dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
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
        }else status.addView(text("Актуальный доступ к ПК пока не подтверждён",15f,muted))
        offlineCopy?.takeIf{copyCurrent()}?.let {
            status.addView(text("Локальная защищённая копия до "+epochText(it.offlineUntil),14f,muted))
            status.addView(text("Сведения на телефоне не обновляются без ПК. Отключение телефона удаляет копию.",13f,muted))
        }
        body.addView(status)
        body.addView(button("Оформление: "+CourtAppearance.read(this).title+" ▾"){chooseAppearance()})
        val detailsBinding=monitorBinding ?: offlineCopy?.binding
        if(detailsBinding!=null){
            val granted=detailGranted(detailsBinding)
            body.addView(button(if(granted)"Отключить публичные реквизиты" else "Получать публичные реквизиты"){togglePublicDetails(detailsBinding,!granted)}.apply{isEnabled=!loading})
        }
        if(copyConsent()!=null)body.addView(button("Выключить хранение локальной копии",CourtUi.Action.SECONDARY){disableLocalCopy()})
        else if(localOnly && liveCurrent() && snapshot!=null)body.addView(button("Сохранять локальную копию",CourtUi.Action.SECONDARY){enableLocalCopy()}.apply{isEnabled=!loading})
        body.addView(label("Подключение телефона"))
        body.addView(label("На ПК откройте компонент локального подключения CourtMonitor. Подключите телефон к той же сети Wi-Fi."))
        if(BuildConfig.PERSONAL_ORIGIN.isEmpty()) {
            body.addView(label("Серверный способ не настроен; доступно личное подключение по QR в локальной сети."))
        }
        body.addView(button("Сканировать QR-код с ПК",CourtUi.Action.PRIMARY){startQrScanner()}.apply{isEnabled=!loading&&!scannerOpen})
        run {
            body.addView(label("Можно также ввести код вручную. Код даёт разрешение только на просмотр; не пересылайте его."))
            val field=EditText(this).apply {
                hint="Код подключения";inputType=InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
                setSingleLine(true);setText(draft);isSaveEnabled=false
                imeOptions=imeOptions or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
                importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
                ui.field(this)
            }
            body.addView(text("Код подключения",13f,muted,true).apply{pad(this,16,6)})
            codeInput=field;body.addView(field,LinearLayout.LayoutParams(-1,-2).apply{setMargins(dp(12),0,dp(12),dp(4))})
            body.addView(button("Применить код"){
                val entered=field.text.toString();field.text.clear()
                if(entered.isNotEmpty()&&!loading)confirmPair(entered)
            }.apply{isEnabled=!loading})
            body.addView(button("Обновить статус"){refresh()}.apply{isEnabled=!loading})
            if(paired)body.addView(button("Отключить телефон",CourtUi.Action.DANGER){
                AlertDialog.Builder(this).setTitle("Отключить телефон?")
                    .setMessage("Это удалит локальный ключ и сохранённый список автономного мониторинга. Доступ отзывается на ПК.")
                    .setNegativeButton("Отмена",null).setPositiveButton("Отключить"){_,_->field.text.clear();disconnect()}.show()
            }.apply{isEnabled=!loading})
        }
        // Download distribution is not published yet. Do not reuse the pairing
        // QR or server origin and do not accept a URL from account data or preferences.
        body.addView(label(getString(R.string.personal_windows_download_title)))
        body.addView(label(getString(R.string.personal_windows_download_notice)))
        body.addView(Button(this).apply {
            text=getString(R.string.personal_windows_download_unavailable)
            ui.style(this,CourtUi.Action.SECONDARY)
            isEnabled=false;isClickable=false
        })
        return ScrollView(this).apply{addView(body)}
    }
}
