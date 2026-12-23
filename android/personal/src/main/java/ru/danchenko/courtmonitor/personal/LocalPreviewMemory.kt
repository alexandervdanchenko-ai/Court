package ru.danchenko.courtmonitor.personal

import android.graphics.Bitmap
import android.os.ParcelFileDescriptor
import android.system.Os
import android.system.OsConstants
import androidx.annotation.RequiresApi
import java.io.IOException
import java.nio.ByteBuffer
import ru.danchenko.courtmonitor.core.LocalDocumentPreviewPolicy as Policy

/** Public API 30 memory descriptor. Never falls back to a named file or URI. */
@RequiresApi(30)
internal object LocalPreviewMemory {
    fun create(bytes:ByteArray):ParcelFileDescriptor {
        require(bytes.size in 1..Policy.MAX_SOURCE_BYTES)
        val fd=Os.memfd_create("court-preview",OsConstants.MFD_CLOEXEC)
        try {
            var offset=0
            while(offset<bytes.size){
                val n=Os.write(fd,bytes,offset,bytes.size-offset)
                if(n<=0)throw IOException("memory descriptor write failed")
                offset+=n
            }
            Os.lseek(fd,0,OsConstants.SEEK_SET)
            return ParcelFileDescriptor.dup(fd)
        }finally{Os.close(fd)}
    }

    /** The isolated renderer hands back bounded raw integers, not encoded
     * attacker-controlled PNG/JPEG/PDF requiring another decoder in the host. */
    fun fromBitmap(bitmap:Bitmap):ParcelFileDescriptor {
        val w=bitmap.width;val h=bitmap.height
        val raw=ByteArray(Policy.rawBytes(w,h))
        val colors=IntArray(w*h)
        try{
            bitmap.getPixels(colors,0,w,0,0,w,h)
            ByteBuffer.wrap(raw).asIntBuffer().put(colors)
            return create(raw)
        }finally{colors.fill(0);raw.fill(0)}
    }
    fun toBitmap(fd:ParcelFileDescriptor,w:Int,h:Int):Bitmap {
        val expected=Policy.rawBytes(w,h)
        val raw=ByteArray(expected);val colors=IntArray(w*h)
        try{
            if(fd.statSize!=expected.toLong())throw IOException("preview length mismatch")
            Os.lseek(fd.fileDescriptor,0,OsConstants.SEEK_SET)
            var offset=0
            while(offset<raw.size){
                val n=Os.read(fd.fileDescriptor,raw,offset,raw.size-offset)
                if(n<=0)throw IOException("preview truncated")
                offset+=n
            }
            ByteBuffer.wrap(raw).asIntBuffer().get(colors)
            return Bitmap.createBitmap(colors,w,h,Bitmap.Config.ARGB_8888)
        }finally{colors.fill(0);raw.fill(0)}
    }
}
internal class PreviewInput(val descriptor:ParcelFileDescriptor,val mime:String,val size:Int):AutoCloseable {
    override fun toString()="PreviewInput(redacted)"
    override fun close(){try{descriptor.close()}catch(_:IOException){}}
}
