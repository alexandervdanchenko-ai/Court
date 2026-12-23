package ru.danchenko.courtmonitor.core

import org.junit.Assert.*
import org.junit.Test

class LocalDocumentPreviewPolicyTest {
    @Test fun boundedPageAndImageDimensions(){
        val p=LocalDocumentPreviewPolicy
        for((w,h) in listOf(595 to 842,100_000 to 1,1 to 100_000,1920 to 1080,100_000 to 100_000)){
            val b=p.pdfSize(w,h);assertTrue(p.rawBytes(b.width,b.height)<=p.MAX_PIXELS*4)
        }
        assertEquals(1,p.imageSample(400,300))
        assertTrue(p.imageSample(10_000,10_000)>1)
        assertThrows(IllegalArgumentException::class.java){p.imageSample(32_768,32_768)}
        assertThrows(IllegalArgumentException::class.java){p.rawBytes(1600,1600)}
        assertThrows(IllegalArgumentException::class.java){p.rawBytes(-1,20)}
    }
    @Test fun exactInputAndPageLimits(){
        val p=LocalDocumentPreviewPolicy
        p.input("application/pdf",16L*1024*1024,9999)
        p.input("image/jpeg",1,0);p.page(0,1)
        assertThrows(IllegalArgumentException::class.java){p.input("image/png",1,1)}
        assertThrows(IllegalArgumentException::class.java){p.input("image/svg+xml",1,0)}
        assertThrows(IllegalArgumentException::class.java){p.input("application/pdf",0,0)}
        assertThrows(IllegalArgumentException::class.java){p.page(2,2)}
        assertThrows(IllegalArgumentException::class.java){p.page(0,10001)}
    }
}
