package ru.danchenko.courtmonitor.core

import kotlin.math.floor
import kotlin.math.sqrt

/** Shared IPC/rendering bounds. One explicitly requested page, never a document cache. */
object LocalDocumentPreviewPolicy {
    const val MAX_SOURCE_BYTES=16*1024*1024
    const val MAX_SIDE=1600
    const val MAX_PIXELS=1_200_000
    const val MAX_PAGES=10_000
    data class Size(val width:Int,val height:Int)

    fun rawBytes(width:Int,height:Int):Int {
        require(width in 1..MAX_SIDE && height in 1..MAX_SIDE)
        val pixels=width.toLong()*height
        require(pixels<=MAX_PIXELS)
        return (pixels*4).toInt()
    }
    fun pdfSize(width:Int,height:Int):Size {
        require(width in 1..100_000 && height in 1..100_000)
        val scale=minOf(MAX_SIDE.toDouble()/width,MAX_SIDE.toDouble()/height,
            sqrt(MAX_PIXELS.toDouble()/(width.toDouble()*height)),2.0)
        val w=maxOf(1,floor(width*scale).toInt())
        val h=maxOf(1,floor(height*scale).toInt())
        rawBytes(w,h)
        return Size(w,h)
    }
    fun imageSample(width:Int,height:Int):Int {
        require(width in 1..32_768 && height in 1..32_768 && width.toLong()*height<=100_000_000L)
        var sample=1
        while(true){
            val w=(width+sample-1)/sample;val h=(height+sample-1)/sample
            if(w<=MAX_SIDE && h<=MAX_SIDE && w.toLong()*h<=MAX_PIXELS)return sample
            sample*=2
        }
    }
    fun page(page:Int,count:Int){require(count in 1..MAX_PAGES && page in 0 until count)}
    fun input(mime:String,size:Long,page:Int){
        require(size in 1..MAX_SOURCE_BYTES.toLong())
        require(mime in setOf("application/pdf","image/png","image/jpeg"))
        require(page in 0 until MAX_PAGES && (mime=="application/pdf" || page==0))
    }
}
