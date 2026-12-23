package ru.danchenko.courtmonitor.core

import java.io.ByteArrayInputStream
import java.nio.file.Files
import java.nio.file.Path
import javax.crypto.spec.SecretKeySpec
import org.junit.Assert.*
import org.junit.Test
import org.junit.Assume.assumeNoException

class LocalDocumentVaultTest {
    private val case1="12345678-1234-4234-8234-123456789abc"
    private val case2="22345678-1234-4234-8234-123456789abc"
    private val raw="%PDF-1.7\nSynthetic fixture\n%%EOF".toByteArray()
    private val key=SecretKeySpec(ByteArray(32){it.toByte()},"AES")
    private fun withRoot(test:(Path)->Unit) {
        val root=Files.createTempDirectory("vault-synthetic")
        try{test(root)}finally{Files.walk(root).use{it.sorted(Comparator.reverseOrder()).forEach(Files::deleteIfExists)}}
    }
    private fun vault(root:Path,caseExists:(String)->Boolean={it==case1||it==case2},limit:Int=1024)=
        LocalDocumentVault(root,key,caseExists,{1798033106L},limit)
    private fun add(v:LocalDocumentVault,c:String=case1,n:String="fixture.pdf",m:String="application/pdf",
                    bytes:ByteArray=raw,confirmed:Boolean=true,size:Long?=bytes.size.toLong())=
        v.importDocument(c,n,m,ByteArrayInputStream(bytes),confirmed,size)
    private fun rejected(block:()->Unit){
        try{block();fail("Expected rejection")}catch(_:Exception){}
    }
    @Test fun encryptedOriginalAndMetadataOnlyLocal()=withRoot{root->
        val v=vault(root);val m=add(v).document
        assertEquals(case1,m.caseId);assertEquals(raw.size,m.size);assertEquals("fixture.pdf",m.displayName)
        assertEquals(64,m.sha256.length);assertArrayEquals(raw,v.readOriginal(case1,m.id))
        assertEquals(listOf(m),vault(root).list(case1))
        val dir=root.resolve(case1).resolve(m.id)
        assertFalse(Files.readAllBytes(dir.resolve("original.bin")).contentEquals(raw))
        assertFalse(String(Files.readAllBytes(dir.resolve("meta.bin")),Charsets.ISO_8859_1).contains("fixture.pdf"))
        assertTrue(v.list(case2).isEmpty())
        assertFalse(m.toString().contains("fixture.pdf"))
    }
    @Test fun duplicateIsWithinCaseAndOriginalVerified()=withRoot{root->
        val v=vault(root);val a=add(v);val b=add(v,n="other.pdf")
        assertFalse(a.duplicate);assertTrue(b.duplicate);assertEquals(a.document,b.document)
        assertEquals(1,v.list(case1).size)
        val c=add(v,c=case2)
        assertFalse(c.duplicate);assertNotEquals(a.document.id,c.document.id)
        Files.delete(root.resolve(case1).resolve(a.document.id).resolve("original.bin"))
        rejected{add(v)}
    }
    @Test fun rejectsTraversalWrongCaseMimeSignatureSizeAndNoConsent()=withRoot{root->
        val v=vault(root,limit=64)
        rejected{add(v,confirmed=false)}
        rejected{add(v,c="../outside")}
        rejected{add(v,c="33345678-1234-4234-8234-123456789abc")}
        for(n in listOf("../x.pdf","x\\y.pdf","x\u202e.pdf",".x.pdf","x.pdf.exe","x.docx","x:evil.pdf"))
            rejected{add(v,n=n)}
        rejected{add(v,m="image/png")}
        rejected{add(v,bytes="not a PDF".toByteArray())}
        rejected{add(v,size=5)}
        rejected{add(v,bytes=ByteArray(65),size=null)}
        assertTrue(v.list(case1).isEmpty())
        assertEquals(0,Files.list(root).use{it.count()})
    }
    @Test fun rollbackAfterEncryptedStagingIfCaseDisappears()=withRoot{root->
        var calls=0
        val v=vault(root,caseExists={++calls<=2})
        rejected{add(v)}
        assertTrue(vault(root).list(case1).isEmpty())
        assertEquals(0,Files.list(root.resolve(case1)).use{it.count()})
    }
    @Test fun rejectsTamperingAndCrossCaseSwap()=withRoot{root->
        val v=vault(root);val a=add(v).document;val b=add(v,c=case2).document
        val pa=root.resolve(case1).resolve(a.id).resolve("original.bin")
        val pb=root.resolve(case2).resolve(b.id).resolve("original.bin")
        Files.copy(pa,pb,java.nio.file.StandardCopyOption.REPLACE_EXISTING)
        rejected{v.readOriginal(case2,b.id)}
        val changed=Files.readAllBytes(pa).also{it[it.lastIndex]=(it.last().toInt() xor 1).toByte()}
        Files.write(pa,changed)
        rejected{v.readOriginal(case1,a.id)}
        assertEquals(1,v.list(case1).size)
    }
    @Test fun parentDeletionGuardIncludesHiddenEntries()=withRoot{root->
        val v=vault(root);assertFalse(v.hasStoredEntries(case1))
        val m=add(v).document;assertTrue(v.hasStoredEntries(case1))
        assertFalse(v.hasStoredEntries(case2))
        assertEquals(DocumentDelete.REMOVED,v.deleteDocument(case1,m.id,true))
        assertFalse(v.hasStoredEntries(case1))
        Files.createDirectory(root.resolve(case1).resolve(".pending-synthetic"))
        assertTrue(v.hasStoredEntries(case1));assertTrue(v.list(case1).isEmpty())
        rejected{v.hasStoredEntries("../outside")}
    }
    @Test fun refusesBadKeyAndNonRegularOriginal()=withRoot{root->
        val v=vault(root);val m=add(v).document
        val wrong=LocalDocumentVault(root,SecretKeySpec(ByteArray(32){9},"AES"),{true},{1})
        rejected{wrong.list(case1)}
        val file=root.resolve(case1).resolve(m.id).resolve("original.bin")
        Files.delete(file);Files.createDirectory(file)
        rejected{v.readOriginal(case1,m.id)}
    }
    @Test fun refusesSymlinkWhenSupported()=withRoot{root->
        val v=vault(root);val m=add(v).document
        val file=root.resolve(case1).resolve(m.id).resolve("original.bin")
        val other=root.resolve("other");Files.write(other, raw);Files.delete(file)
        try { Files.createSymbolicLink(file,other) }
        catch(e:java.nio.file.FileSystemException) {
            // Standard Windows users may lack SeCreateSymbolicLinkPrivilege.
            // Report the fixture as skipped, never weaken the production check.
            if(System.getProperty("os.name").startsWith("Windows",ignoreCase=true))
                assumeNoException("Host cannot create a synthetic symbolic link",e)
            else throw e
        } catch(e:UnsupportedOperationException) {
            assumeNoException("Host filesystem does not support symbolic links",e)
        }
        assertTrue(Files.isSymbolicLink(file))
        rejected{v.readOriginal(case1,m.id)}
        assertArrayEquals(raw,Files.readAllBytes(other))
    }
}

