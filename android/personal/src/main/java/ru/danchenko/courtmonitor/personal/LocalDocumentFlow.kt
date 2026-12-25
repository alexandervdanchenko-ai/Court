package ru.danchenko.courtmonitor.personal

import android.app.Activity
import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.widget.ImageView
import ru.danchenko.courtmonitor.core.LocalDocumentPreviewPolicy as Policy
import android.provider.OpenableColumns
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.IOException
import java.util.concurrent.Executor
import ru.danchenko.courtmonitor.core.DocumentDelete
import ru.danchenko.courtmonitor.core.DocumentImportSpec
import ru.danchenko.courtmonitor.core.DocumentUiResult
import ru.danchenko.courtmonitor.core.LocalDocument
import ru.danchenko.courtmonitor.core.LocalDocumentController

/** Local document list and explicit Storage Access Framework import. No path,
 * persistent URI grant, plaintext export, network or background polling.
 * The result is retained in memory only while returning from the system picker.
 */
internal class LocalDocumentFlow(
    private val activity:Activity,
    private val controller:LocalDocumentController,
    private val worker:Executor,
    private val post:(()->Unit)->Unit,
    private val active:()->Boolean,
) {
    companion object {
        const val REQUEST=4831
        private const val PAGE=40
        internal fun pickerIntent()=Intent(Intent.ACTION_OPEN_DOCUMENT).apply{
            addCategory(Intent.CATEGORY_OPENABLE)
            type="*/*"
            putExtra(Intent.EXTRA_MIME_TYPES,arrayOf("application/pdf","image/png","image/jpeg"))
            putExtra(Intent.EXTRA_ALLOW_MULTIPLE,false)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        internal fun selectedUri(resultCode:Int,data:Intent?):Uri? {
            if(resultCode!=Activity.RESULT_OK || data==null)return null
            if(data.flags and Intent.FLAG_GRANT_READ_URI_PERMISSION==0)return null
            val uri=data.data ?:return null
            if(uri.scheme!="content" || uri.authority.isNullOrBlank())return null
            val clips=data.clipData
            if(clips!=null && (clips.itemCount!=1 || clips.getItemAt(0).uri!=uri))return null
            return uri
        }
    }
    private class Returned(val caseId:String,val uri:Uri?) {
        override fun toString()="Returned(redacted)"
    }
    private val ui=CourtUi(activity)
    private var dialog:AlertDialog?=null
    private var previewClient:LocalPreviewClient?=null
    private var previewPage:PreviewPage?=null
    private var previewImage:ImageView?=null
    private var caseId:String?=null
    private var pickerCase:String?=null
    private var returned:Returned?=null
    @Volatile private var generation=0L

    private fun valid(id:String,token:Long)=active() && caseId==id && generation==token

    fun open(id:String){
        close()
        if(!active())return
        caseId=id;load()
    }
    private fun dismissDialog(){
        val previous=dialog;dialog=null;previous?.dismiss()
    }
    private fun clearRender(){
        previewClient?.cancel();previewClient=null
        previewImage?.setImageDrawable(null);previewImage=null
        previewPage?.close();previewPage=null
    }
    private fun conceal(){
        generation++;controller.hide();dismissDialog();clearRender();caseId=null;returned=null
    }
    /** A system picker temporarily pauses the Activity; its one in-memory
     * outstanding case id is the only selection state allowed across this pause. */
    fun pause(){conceal()}
    fun close(){conceal();pickerCase=null}

    fun result(resultCode:Int,data:Intent?){
        val id=pickerCase ?:return
        pickerCase=null
        returned=Returned(id,selectedUri(resultCode,data))
        if(active())resume()
    }
    fun resume(){
        val selection=returned ?:return
        returned=null
        if(!active())return
        generation++;caseId=selection.caseId
        val uri=selection.uri
        if(uri==null)load("Файл не выбран или доступ не предоставлен.")
        else inspect(selection.caseId,uri)
    }
    private fun show(next:AlertDialog){
        dismissDialog();dialog=next
        next.setOnDismissListener{if(dialog===next){dialog=null;close()}}
        next.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        next.show();next.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
    }
    private fun message(text:String,retry:Boolean=false){
        if(!active() || caseId==null)return
        val builder=AlertDialog.Builder(activity).setTitle("Локальные документы")
            .setMessage(text).setNegativeButton("Закрыть",null)
        if(retry)builder.setPositiveButton("Обновить"){_,_->dismissDialog();load()}
        show(builder.create())
    }
    private fun load(note:String?=null){
        val id=caseId ?:return
        val token=generation
        if(!valid(id,token))return
        dismissDialog();clearRender()
        message("Читаем защищённый перечень документов…")
        val started=controller.list(id){result->if(valid(id,token))accept(result,note)}
        if(!started)message("Предыдущая операция завершается. Повторите проверку.",true)
    }
    private fun accept(result:DocumentUiResult,note:String?=null){
        when(result){
            is DocumentUiResult.Ready->{
                val outcome=when{
                    result.added?.duplicate==true->"Этот файл уже сохранён в данном деле."
                    result.added!=null->"Документ сохранён в защищённом хранилище."
                    result.removed==DocumentDelete.REMOVED_PENDING_CLEANUP->"Документ скрыт; очистка зашифрованного остатка не подтверждена."
                    result.removed==DocumentDelete.REMOVED->"Локальная копия документа удалена."
                    else->note
                }
                showList(result.documents,0,outcome)
            }
            is DocumentUiResult.CommittedListUnavailable->message("Операция завершена, перечень недоступен. Обновите список.",true)
            DocumentUiResult.Failed->message("Не удалось подтвердить операцию. Проверьте перечень и доступ к делу.",true)
        }
    }
    private fun addButton(body:LinearLayout,label:String,role:CourtUi.Action=CourtUi.Action.SECONDARY,run:()->Unit){
        body.addView(Button(activity).apply{text=label;ui.style(this,role);setOnClickListener{run()}},
            LinearLayout.LayoutParams(-1,-2))
    }
    private fun addText(body:LinearLayout,value:String){
        body.addView(TextView(activity).apply{text=value;textSize=14f;typeface=ui.font();setTextColor(ui.ink)
            setPadding(0,ui.dp(5),0,ui.dp(5))})
    }
    private fun showList(documents:List<LocalDocument>,start:Int,note:String?){
        val id=caseId ?:return
        val token=generation
        if(!valid(id,token))return
        val offset=start.coerceIn(0,maxOf(0,documents.size-1))
        val body=LinearLayout(activity).apply{orientation=LinearLayout.VERTICAL
            setPadding(ui.dp(16),ui.dp(8),ui.dp(16),ui.dp(8))}
        note?.let{addText(body,it)}
        addText(body,"Только на телефоне. PDF, PNG, JPEG до 16 МБ. Просмотр на Android 11 и новее, без экспорта.")
        addButton(body,"Импортировать файл",CourtUi.Action.PRIMARY){if(valid(id,token))choose(id)}
        addButton(body,"Обновить"){if(valid(id,token))load()}
        if(documents.isEmpty())addText(body,"В данном деле нет локальных документов.")
        else {
            val end=minOf(documents.size,offset+PAGE)
            addText(body,"Документы ${offset+1}–$end из ${documents.size}")
            for(item in documents.subList(offset,end)){
                addText(body,"${item.displayName} · ${item.size} байт")
                addButton(body,"Просмотреть"){if(valid(id,token))openPreview(item,0)}
                addButton(body,"Удалить локальную копию",CourtUi.Action.DANGER){if(valid(id,token))confirmDelete(item)}
            }
            if(offset>0)addButton(body,"Назад"){showList(documents,maxOf(0,offset-PAGE),note)}
            if(end<documents.size)addButton(body,"Далее"){showList(documents,end,note)}
        }
        show(AlertDialog.Builder(activity).setTitle("Документы дела")
            .setView(ScrollView(activity).apply{addView(body)})
            .setNegativeButton("Закрыть",null).create())
    }
    private fun openPreview(item:LocalDocument,page:Int){
        val id=caseId ?:return
        val token=generation
        if(!valid(id,token) || item.caseId!=id)return
        dismissDialog();clearRender()
        if(Build.VERSION.SDK_INT<30){message("Локальный просмотр без временных файлов требует Android 11 или новее.",true);return}
        message("Готовим изолированный просмотр выбранной страницы…")
        val started=controller.preview<PreviewInput>(id,item.id,true,{meta,bytes->
            Policy.input(meta.mime,bytes.size.toLong(),page)
            PreviewInput(LocalPreviewMemory.create(bytes),meta.mime,bytes.size)
        }){prepared->
            if(!valid(id,token)){prepared?.close();return@preview}
            if(prepared==null){message("Не удалось подтвердить чтение выбранного документа.",true);return@preview}
            try {
                val client=LocalPreviewClient(activity,worker,prepared,page){result->
                    if(!valid(id,token)){result?.close();return@LocalPreviewClient}
                    previewClient=null
                    if(result==null)message("Невозможно безопасно показать страницу. Документ сохранён без изменений.",true)
                    else showPreview(item,result)
                }
                previewClient=client;client.start()
            }catch(_:Exception){prepared.close();message("Просмотр недоступен.",true)}
        }
        if(!started)message("Предыдущая операция завершается.",true)
    }
    private fun showPreview(item:LocalDocument,result:PreviewPage){
        val id=caseId ?:run{result.close();return}
        val token=generation
        if(!valid(id,token)){result.close();return}
        previewPage=result
        val body=LinearLayout(activity).apply{orientation=LinearLayout.VERTICAL
            setPadding(ui.dp(10),ui.dp(8),ui.dp(10),ui.dp(8))}
        addText(body,"Страница ${result.page+1} из ${result.count}. Локальный просмотр без экспорта.")
        body.addView(ImageView(activity).apply{
            adjustViewBounds=true;scaleType=ImageView.ScaleType.FIT_CENTER
            contentDescription="Локальный предпросмотр страницы"
            setImageBitmap(result.bitmap)
        }.also{previewImage=it},LinearLayout.LayoutParams(-1,-2))
        if(result.page>0)addButton(body,"Предыдущая страница"){if(valid(id,token))openPreview(item,result.page-1)}
        if(result.page+1<result.count)addButton(body,"Следующая страница"){if(valid(id,token))openPreview(item,result.page+1)}
        addButton(body,"К перечню документов"){if(valid(id,token))load()}
        show(AlertDialog.Builder(activity).setTitle("Просмотр документа")
            .setView(ScrollView(activity).apply{addView(body)})
            .setNegativeButton("Закрыть",null).create())
    }
    private fun choose(id:String){
        if(pickerCase!=null || !active() || caseId!=id)return
        pickerCase=id;dismissDialog()
        try{activity.startActivityForResult(pickerIntent(),REQUEST)}
        catch(_:Exception){pickerCase=null;load("Системный выбор файла недоступен.")}
    }
    private fun inspect(id:String,uri:Uri){
        val token=generation
        if(!valid(id,token))return
        message("Читаем только метаданные выбранного файла…")
        try{
            worker.execute{
                if(generation!=token)return@execute
                val spec=runCatching{
                    val resolver=activity.contentResolver
                    val mime=resolver.getType(uri) ?:throw IOException("MIME unavailable")
                    resolver.query(uri,arrayOf(OpenableColumns.DISPLAY_NAME,OpenableColumns.SIZE),null,null,null)?.use{c->
                        require(c.moveToFirst())
                        val n=c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        require(n>=0 && !c.isNull(n))
                        val size=c.getColumnIndex(OpenableColumns.SIZE).let{if(it<0 || c.isNull(it)) null else c.getLong(it)}
                        DocumentImportSpec.from(c.getString(n),mime,size)
                    } ?: throw IOException("metadata unavailable")
                }
                post{
                    if(valid(id,token))spec.onSuccess{confirmImport(id,uri,it)}
                        .onFailure{load("Файл не поддерживается, слишком велик или недоступен.")}
                }
            }
        }catch(_:Exception){load("Не удалось прочитать метаданные файла.")}
    }
    private fun confirmImport(id:String,uri:Uri,spec:DocumentImportSpec){
        val token=generation
        if(!valid(id,token))return
        show(AlertDialog.Builder(activity).setTitle("Скопировать файл в дело?")
            .setMessage("${spec.displayName}\nКопия будет зашифрована на телефоне. Исходный файл не изменяется и никуда не отправляется.")
            .setNegativeButton("Отмена"){_,_->dismissDialog();load()}
            .setPositiveButton("Импортировать"){_,_->
                if(!valid(id,token))return@setPositiveButton
                dismissDialog();message("Сохраняем зашифрованную копию…")
                val started=controller.importSelected(id,spec,true,
                    {activity.contentResolver.openInputStream(uri) ?: throw IOException("selected stream unavailable")}){
                    if(valid(id,token))accept(it)
                }
                if(!started)message("Предыдущая операция завершается.",true)
            }.create())
    }
    private fun confirmDelete(item:LocalDocument){
        val id=caseId ?:return
        val token=generation
        if(!valid(id,token) || item.caseId!=id)return
        show(AlertDialog.Builder(activity).setTitle("Удалить локальную копию?")
            .setMessage("${item.displayName}\nИсходный файл и документы на ПК не затрагиваются.")
            .setNegativeButton("Отмена"){_,_->dismissDialog();load()}
            .setPositiveButton("Удалить"){_,_->
                if(!valid(id,token))return@setPositiveButton
                dismissDialog();message("Удаляем выбранную локальную копию…")
                val started=controller.delete(id,item.id,true){if(valid(id,token))accept(it)}
                if(!started)message("Предыдущая операция завершается.",true)
            }.create())
    }
}
