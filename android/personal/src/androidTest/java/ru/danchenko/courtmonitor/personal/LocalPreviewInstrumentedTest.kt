package ru.danchenko.courtmonitor.personal

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.pdf.PdfDocument
import android.os.Build
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.ByteArrayOutputStream
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import androidx.annotation.RequiresApi
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/** Synthetic documents only. No app vault, pairing, data provider or network. */
@RunWith(AndroidJUnit4::class)
class LocalPreviewInstrumentedTest {
    @RequiresApi(30)
    private fun render(bytes:ByteArray,mime:String,page:Int,count:Int){
        val context=ApplicationProvider.getApplicationContext<Context>()
        val input=try{PreviewInput(LocalPreviewMemory.create(bytes),mime,bytes.size)}finally{bytes.fill(0)}
        val worker=Executors.newSingleThreadExecutor()
        val latch=CountDownLatch(1)
        var result:PreviewPage?=null
        val instrumentation=InstrumentationRegistry.getInstrumentation()
        var client:LocalPreviewClient?=null
        try{
            instrumentation.runOnMainSync{client=LocalPreviewClient(context,worker,input,page){value->result=value;latch.countDown()};client?.start()}
            assertTrue("isolated renderer timed out",latch.await(60,TimeUnit.SECONDS))
            val received=requireNotNull(result)
            assertEquals(page,received.page);assertEquals(count,received.count)
            assertTrue(received.bitmap.width>0 && received.bitmap.height>0)
        }finally{
            instrumentation.runOnMainSync{client?.cancel()}
            result?.close();input.close();worker.shutdownNow()
        }
    }
    @Test fun syntheticImageAndSecondPdfPage(){
        assumeTrue(Build.VERSION.SDK_INT>=30)
        if(Build.VERSION.SDK_INT>=30){
            val bmp=Bitmap.createBitmap(20,30,Bitmap.Config.ARGB_8888)
            val png=ByteArrayOutputStream()
            try{bmp.eraseColor(Color.BLUE);assertTrue(bmp.compress(Bitmap.CompressFormat.PNG,100,png))}finally{bmp.recycle()}
            render(png.toByteArray(),"image/png",0,1)
            val output=ByteArrayOutputStream()
            val doc=PdfDocument()
            try{
                repeat(2){index->val p=doc.startPage(PdfDocument.PageInfo.Builder(100,140,index+1).create());p.canvas.drawColor(Color.WHITE);doc.finishPage(p)}
                doc.writeTo(output)
            }finally{doc.close()}
            render(output.toByteArray(),"application/pdf",1,2)
        }
    }
}
