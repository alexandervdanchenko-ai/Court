package ru.danchenko.courtmonitor.personal

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.graphics.Bitmap
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.ParcelFileDescriptor
import java.util.concurrent.Executor
import ru.danchenko.courtmonitor.core.LocalDocumentPreviewPolicy as Policy

internal class PreviewPage(val bitmap:Bitmap,val page:Int,val count:Int):AutoCloseable {
    override fun toString()="PreviewPage(redacted)"
    override fun close(){bitmap.recycle()}
}

/** There is only one foreground request. Unbind on cancel, timeout or result;
 * the disposable isolated renderer cannot read the app's local source files. */
internal class LocalPreviewClient(
    private val context:Context,
    private val worker:Executor,
    private val input:PreviewInput,
    private val page:Int,
    private val done:(PreviewPage?)->Unit,
):ServiceConnection {
    private val main=Handler(Looper.getMainLooper())
    private var bound=false
    private var finished=false
    private var reading=false
    private val timeout=Runnable{finish(null)}
    private val replies=Messenger(Handler(Looper.getMainLooper()){message->receive(message);true})

    fun start(){
        if(finished)return
        if(Build.VERSION.SDK_INT<30){finish(null);return}
        try{
            Policy.input(input.mime,input.size.toLong(),page)
            bound=context.bindService(Intent(context,IsolatedDocumentRenderer::class.java),this,Context.BIND_AUTO_CREATE)
            if(!bound){finish(null);return}
            main.postDelayed(timeout,45_000)
        }catch(_:Exception){finish(null)}
    }
    override fun onServiceConnected(name:ComponentName,binder:IBinder){
        if(finished){input.close();return}
        try{
            Messenger(binder).send(Message.obtain(null,IsolatedDocumentRenderer.RENDER).apply{
                replyTo=replies
                data=Bundle().apply{
                    putParcelable(IsolatedDocumentRenderer.FD,input.descriptor)
                    putString(IsolatedDocumentRenderer.MIME,input.mime)
                    putInt(IsolatedDocumentRenderer.SIZE,input.size)
                    putInt(IsolatedDocumentRenderer.PAGE,page)
                }
            })
        }catch(_:Exception){finish(null)}finally{input.close()}
    }
    override fun onServiceDisconnected(name:ComponentName){finish(null)}
    override fun onBindingDied(name:ComponentName){finish(null)}
    override fun onNullBinding(name:ComponentName){finish(null)}

    @Suppress("DEPRECATION")
    private fun receive(message:Message){
        val fd=try{message.data.getParcelable<ParcelFileDescriptor>(IsolatedDocumentRenderer.FD)}catch(_:Exception){null}
        if(finished || reading){try{fd?.close()}catch(_:Exception){};return}
        if(Build.VERSION.SDK_INT<30 || message.what!=IsolatedDocumentRenderer.RESULT ||
            !message.data.getBoolean(IsolatedDocumentRenderer.OK) || fd==null){
            try{fd?.close()}catch(_:Exception){};finish(null);return
        }
        val w=message.data.getInt(IsolatedDocumentRenderer.WIDTH,-1)
        val h=message.data.getInt(IsolatedDocumentRenderer.HEIGHT,-1)
        val p=message.data.getInt(IsolatedDocumentRenderer.PAGE,-1)
        val count=message.data.getInt(IsolatedDocumentRenderer.COUNT,-1)
        try{
            require(p==page && (input.mime=="application/pdf" || count==1))
            Policy.page(p,count);require(fd.statSize==Policy.rawBytes(w,h).toLong())
            reading=true
            worker.execute {
                val result=try{fd.use{PreviewPage(LocalPreviewMemory.toBitmap(it,w,h),p,count)}}
                    catch(_:Exception){null}catch(_:OutOfMemoryError){null}
                if(!main.post{finish(result)})result?.close()
            }
        }catch(_:Exception){try{fd.close()}catch(_:Exception){};finish(null)}
    }
    fun cancel(){
        if(finished)return
        finished=true;cleanup()
    }
    private fun finish(result:PreviewPage?){
        if(finished){result?.close();return}
        finished=true;cleanup()
        try{done(result)}catch(_:Exception){result?.close()}
    }
    private fun cleanup(){
        main.removeCallbacks(timeout);input.close()
        if(bound){bound=false;try{context.unbindService(this)}catch(_:Exception){}}
    }
}
