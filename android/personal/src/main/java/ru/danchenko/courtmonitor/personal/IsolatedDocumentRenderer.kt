package ru.danchenko.courtmonitor.personal

import android.app.Service
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.pdf.PdfRenderer
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Message
import android.os.Messenger
import android.os.ParcelFileDescriptor
import android.os.Process
import android.system.Os
import android.system.OsConstants
import androidx.annotation.RequiresApi
import ru.danchenko.courtmonitor.core.LocalDocumentPreviewPolicy as Policy

/** No app permissions or private files: manifest-enforced isolated process,
 * bound only for one explicit preview. The host accepts only bounded raw pixels. */
class IsolatedDocumentRenderer:Service() {
    internal companion object {
        const val RENDER=1
        const val RESULT=2
        const val FD="fd"
        const val MIME="mime"
        const val SIZE="size"
        const val PAGE="page"
        const val COUNT="count"
        const val WIDTH="width"
        const val HEIGHT="height"
        const val OK="ok"
    }
    private var thread:HandlerThread?=null
    private var messenger:Messenger?=null
    override fun onBind(intent:Intent?):IBinder? {
        if(Build.VERSION.SDK_INT<30 || !Process.isIsolated())return null
        if(messenger==null){
            val t=HandlerThread("CourtPreviewRender").apply{start()};thread=t
            messenger=Messenger(Handler(t.looper){msg->render(msg);true})
        }
        return messenger?.binder
    }
    @Suppress("DEPRECATION")
    @RequiresApi(30)
    private fun render(msg:Message){
        if(msg.what!=RENDER)return
        val reply=msg.replyTo
        val input=try{msg.data.getParcelable<ParcelFileDescriptor>(FD)}catch(_:Exception){null}
        var output:ParcelFileDescriptor?=null
        try {
            require(reply!=null && input!=null)
            val mime=msg.data.getString(MIME).orEmpty();val size=msg.data.getInt(SIZE,-1)
            val page=msg.data.getInt(PAGE,-1)
            Policy.input(mime,size.toLong(),page)
            require(input.statSize==size.toLong())
            val (bitmap,count)=if(mime=="application/pdf")pdf(input,page) else image(input) to 1
            try {
                Policy.page(page,count)
                val w=bitmap.width;val h=bitmap.height;Policy.rawBytes(w,h)
                output=LocalPreviewMemory.fromBitmap(bitmap)
                reply.send(Message.obtain(null,RESULT).apply{data=Bundle().apply{
                    putBoolean(OK,true);putParcelable(FD,output);putInt(WIDTH,w);putInt(HEIGHT,h)
                    putInt(PAGE,page);putInt(COUNT,count)
                }})
            }finally{bitmap.recycle()}
        }catch(_:Exception){
            try{reply?.send(Message.obtain(null,RESULT).apply{data=Bundle().apply{putBoolean(OK,false)}})}catch(_:Exception){}
        }finally{
            try{output?.close()}catch(_:Exception){}
            try{input?.close()}catch(_:Exception){}
        }
    }
    private fun pdf(input:ParcelFileDescriptor,page:Int):Pair<Bitmap,Int>{
        // Renderer owns its duplicated seekable descriptor. The incoming PFD
        // remains independently owned by render(), including constructor failure.
        Os.lseek(input.fileDescriptor,0,OsConstants.SEEK_SET)
        val owned=input.dup()
        val renderer=try{PdfRenderer(owned)}catch(e:Exception){owned.close();throw e}
        renderer.use{pdf->
            val count=pdf.pageCount;Policy.page(page,count)
            val p=pdf.openPage(page)
            p.use{
                val size=Policy.pdfSize(it.width,it.height)
                val bitmap=Bitmap.createBitmap(size.width,size.height,Bitmap.Config.ARGB_8888)
                try{
                    bitmap.eraseColor(Color.WHITE)
                    it.render(bitmap,null,null,PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                    return bitmap to count
                }catch(e:Exception){bitmap.recycle();throw e}
            }
        }
    }
    private fun image(input:ParcelFileDescriptor):Bitmap{
        Os.lseek(input.fileDescriptor,0,OsConstants.SEEK_SET)
        val bounds=BitmapFactory.Options().apply{inJustDecodeBounds=true}
        BitmapFactory.decodeFileDescriptor(input.fileDescriptor,null,bounds)
        val sample=Policy.imageSample(bounds.outWidth,bounds.outHeight)
        Os.lseek(input.fileDescriptor,0,OsConstants.SEEK_SET)
        val bitmap=BitmapFactory.decodeFileDescriptor(input.fileDescriptor,null,BitmapFactory.Options().apply{
            inSampleSize=sample;inPreferredConfig=Bitmap.Config.ARGB_8888;inScaled=false
        }) ?:throw IllegalArgumentException("image unavailable")
        try{Policy.rawBytes(bitmap.width,bitmap.height);return bitmap}
        catch(e:Exception){bitmap.recycle();throw e}
    }
    override fun onDestroy(){
        messenger=null;thread?.quitSafely();thread=null
        super.onDestroy()
        // Native decoding may be stuck in untrusted content. Terminate only
        // the verified disposable isolated process after unbind, never the app.
        if(Build.VERSION.SDK_INT>=30 && Process.isIsolated())Process.killProcess(Process.myPid())
    }
}
