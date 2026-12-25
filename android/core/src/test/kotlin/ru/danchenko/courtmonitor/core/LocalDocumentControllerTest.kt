package ru.danchenko.courtmonitor.core

import java.io.ByteArrayInputStream
import java.nio.file.Files
import java.nio.file.Path
import java.util.ArrayDeque
import java.util.concurrent.Executor
import javax.crypto.spec.SecretKeySpec
import org.junit.Assert.*
import org.junit.Test

class LocalDocumentControllerTest {
    private val case="11111111-1111-4111-8111-111111111111"
    private val other="22222222-2222-4222-8222-222222222222"
    private val pdf="%PDF-1.7\nSynthetic only\n%%EOF".toByteArray()
    private val key=SecretKeySpec(ByteArray(32){it.toByte()},"AES")
    private fun fixture(run:(Path,LocalDocumentVault)->Unit){
        val root=Files.createTempDirectory("court-doc-controller")
        try{run(root,LocalDocumentVault(root,key,{it==case},{1800000000}))}
        finally{Files.walk(root).use{it.sorted(Comparator.reverseOrder()).forEach(Files::deleteIfExists)}}
    }
    private fun spec()=DocumentImportSpec.from("Синтетика.pdf","application/pdf",pdf.size.toLong())

    @Test fun sanitizationRejectsUnsupportedMimeOrSize(){
        val safe=DocumentImportSpec.from(" ../other\\name\u202e.pdf","application/pdf",null)
        assertFalse(safe.displayName.contains("/"))
        assertFalse(safe.displayName.contains("\\"))
        assertFalse(safe.displayName.contains("\u202e"))
        assertTrue(safe.displayName.endsWith(".pdf"))
        assertFalse(safe.toString().contains("other"))
        for(bad in listOf(
            {DocumentImportSpec.from("x.exe","application/pdf",null)},
            {DocumentImportSpec.from("x.png","image/svg+xml",null)},
            {DocumentImportSpec.from("x.pdf","application/pdf",0)},
            {DocumentImportSpec.from("x.pdf","application/pdf",16L*1024*1024+1)}
        ))assertThrows(IllegalArgumentException::class.java){bad()}
    }

    @Test fun explicitImportDuplicateAndConfirmedDeletion(){
        fixture{root,vault->
            val result=mutableListOf<DocumentUiResult>()
            val ui=LocalDocumentController({vault},Executor{it.run()},{it()})
            var opens=0
            val source={opens++;ByteArrayInputStream(pdf)}
            assertFalse(ui.importSelected(case,spec(),false,source){result.add(it)})
            assertEquals(0,opens)
            assertTrue(ui.importSelected(case,spec(),true,source){result.add(it)})
            val first=result.last() as DocumentUiResult.Ready
            val id=first.documents.single().id
            assertFalse(first.added!!.duplicate)
            assertTrue(ui.importSelected(case,spec(),true,source){result.add(it)})
            val dup=result.last() as DocumentUiResult.Ready
            assertTrue(dup.added!!.duplicate)
            assertEquals(id,dup.documents.single().id)
            assertFalse(ui.delete(case,id,false){result.add(it)})
            assertEquals(1,vault.list(case).size)
            assertTrue(ui.delete(case,id,true){result.add(it)})
            val deleted=result.last() as DocumentUiResult.Ready
            assertEquals(DocumentDelete.REMOVED,deleted.removed)
            assertTrue(deleted.documents.isEmpty())
            Files.newDirectoryStream(root.resolve(case)).use{assertFalse(it.iterator().hasNext())}
        }
    }

    @Test fun missingCaseAndInvalidBytesNeverCommit(){
        fixture{root,vault->
            val ui=LocalDocumentController({vault},Executor{it.run()},{it()})
            val results=mutableListOf<DocumentUiResult>()
            var opens=0
            assertTrue(ui.importSelected(other,spec(),true,{opens++;ByteArrayInputStream(pdf)}){results.add(it)})
            assertEquals(DocumentUiResult.Failed,results.last());assertEquals(0,opens)
            assertTrue(ui.importSelected(case,spec(),true,{ByteArrayInputStream("invalid".toByteArray())}){results.add(it)})
            assertEquals(DocumentUiResult.Failed,results.last())
            assertTrue(vault.list(case).isEmpty())
            assertFalse(Files.exists(root.resolve(case)))
        }
    }

    @Test fun queuedImportCancelledAndLateCallbackSuppressed(){
        fixture{_,vault->
            val tasks=ArrayDeque<Runnable>();val callbacks=ArrayDeque<()->Unit>()
            val controller=LocalDocumentController({vault},Executor{tasks.add(it)},{callbacks.add(it)})
            var calls=0;var opens=0
            val source={opens++;ByteArrayInputStream(pdf)}
            val done:(DocumentUiResult)->Unit={calls++}
            assertTrue(controller.importSelected(case,spec(),true,source,done))
            assertFalse(controller.list(case,done))
            controller.hide()
            tasks.remove().run();callbacks.remove()()
            assertEquals(0,opens);assertEquals(0,calls)
            assertTrue(vault.list(case).isEmpty())
            assertTrue(controller.importSelected(case,spec(),true,source,done))
            tasks.remove().run()
            controller.hide();callbacks.remove()()
            assertEquals(1,opens);assertEquals(0,calls)
            assertEquals(1,vault.list(case).size)
            assertTrue(controller.list(case,done))
            tasks.remove().run();callbacks.remove()()
            assertEquals(1,calls)
        }
    }

    @Test fun unsafeDirectoryAndCrossCaseDeletionFailClosed(){
        fixture{root,vault->
            val doc=vault.importDocument(case,"x.pdf","application/pdf",ByteArrayInputStream(pdf),true).document
            assertThrows(IllegalArgumentException::class.java){vault.deleteDocument(case,doc.id,false)}
            assertThrows(IllegalArgumentException::class.java){vault.deleteDocument(other,doc.id,true)}
            val unexpected=root.resolve(case).resolve(doc.id).resolve("unexpected")
            Files.write(unexpected,byteArrayOf(1))
            assertThrows(IllegalArgumentException::class.java){vault.deleteDocument(case,doc.id,true)}
            assertTrue(Files.exists(unexpected));assertEquals(1,vault.list(case).size)
            Files.delete(unexpected)
            assertEquals(DocumentDelete.REMOVED,vault.deleteDocument(case,doc.id,true))
        }
    }
    private class PreviewResource:AutoCloseable {
        var closed=false
        override fun close(){closed=true}
    }
    @Test fun explicitPreviewWipesOriginalAndClosesUndeliveredResource(){
        fixture{_,vault->
            val doc=vault.importDocument(case,"x.pdf","application/pdf",ByteArrayInputStream(pdf),true).document
            val tasks=ArrayDeque<Runnable>();val callbacks=ArrayDeque<()->Unit>()
            val controller=LocalDocumentController({vault},Executor{tasks.add(it)},{callbacks.add(it)})
            var received:PreviewResource?=null;var source:ByteArray?=null;var preparations=0
            val resource=PreviewResource()
            val prepare:(LocalDocument,ByteArray)->PreviewResource={meta,bytes->
                assertEquals(doc,meta);assertArrayEquals(pdf,bytes);source=bytes;preparations++;resource
            }
            assertFalse(controller.preview(case,doc.id,false,prepare){received=it})
            assertTrue(tasks.isEmpty())
            assertTrue(controller.preview(case,doc.id,true,prepare){received=it})
            controller.hide();tasks.remove().run();callbacks.remove()()
            assertEquals(0,preparations);assertNull(received)
            assertTrue(controller.preview(case,doc.id,true,prepare){received=it})
            tasks.remove().run();assertTrue(source!!.all{it==0.toByte()});assertFalse(resource.closed)
            controller.hide();callbacks.remove()();assertTrue(resource.closed);assertNull(received)
            assertEquals(1,preparations)
            assertEquals(doc,vault.list(case).single())
            val accepted=PreviewResource()
            assertTrue(controller.preview(case,doc.id,true,{_,_->accepted}){received=it})
            tasks.remove().run();callbacks.remove()()
            assertSame(accepted,received);assertFalse(accepted.closed);accepted.close()
        }
    }

}
