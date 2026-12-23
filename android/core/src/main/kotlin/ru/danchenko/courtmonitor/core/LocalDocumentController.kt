package ru.danchenko.courtmonitor.core

import java.io.InputStream
import java.util.Locale
import java.util.concurrent.Executor

/** UI metadata only. Untrusted provider names never select a path or a MIME type. */
class DocumentImportSpec private constructor(val displayName:String,val mime:String,val size:Long?) {
    override fun toString()="DocumentImportSpec(redacted)"
    companion object {
        const val MAX_BYTES=16*1024*1024
        fun from(name:String,mime:String,size:Long?):DocumentImportSpec {
            require(size==null || size in 1..MAX_BYTES.toLong())
            require(name.length in 1..1024)
            val ext=name.substringAfterLast('.',"").lowercase(Locale.ROOT)
            require(when(mime){
                "application/pdf"->ext=="pdf"
                "image/png"->ext=="png"
                "image/jpeg"->ext=="jpg"||ext=="jpeg"
                else->false
            })
            val stem=name.substringBeforeLast('.').map{c->
                if(c in "/\\:<>|?*\"" || Character.isISOControl(c) ||
                    c.code in 0x202a..0x202e || c.code in 0x2066..0x2069) '_' else c
            }.joinToString("").trim{it.isWhitespace()||it=='.'}.take(150).trim{it.isWhitespace()||it=='.'}.ifEmpty{"Документ"}
            return DocumentImportSpec("$stem.$ext",mime,size)
        }
    }
}

sealed interface DocumentUiResult {
    data class Ready(val documents:List<LocalDocument>,val added:DocumentImport?=null,
                     val removed:DocumentDelete?=null):DocumentUiResult
    data class CommittedListUnavailable(val added:DocumentImport?=null,val removed:DocumentDelete?=null):DocumentUiResult
    data object Failed:DocumentUiResult
}

/** Single injected serial disk actor. Closed screens never receive prior rows.
 * Confirmed operations either commit atomically or return failure; no network,
 * file picker, persistent URI grant, plaintext export or background polling.
 */
class LocalDocumentController(private val vault:()->LocalDocumentVault,
                              private val worker:Executor,
                              private val deliver:(()->Unit)->Unit) {
    private val gate=Any()
    private var epoch=0L
    private var serial=0L
    private var busy=false

    fun list(caseId:String,done:(DocumentUiResult)->Unit)=
        submit({DocumentUiResult.Ready(vault().list(caseId))},done)

    fun importSelected(caseId:String,spec:DocumentImportSpec,confirmed:Boolean,source:()->InputStream,
               done:(DocumentUiResult)->Unit):Boolean {
        if(!confirmed)return false
        return submit({
            val v=vault()
            // Reject nonexistent/deleted or unselected case before opening source.
            v.list(caseId)
            val added=source().use{v.importDocument(caseId,spec.displayName,spec.mime,it,true,spec.size)}
            try{DocumentUiResult.Ready(v.list(caseId),added=added)}
            catch(_:Exception){DocumentUiResult.CommittedListUnavailable(added=added)}
        },done)
    }

    fun delete(caseId:String,id:String,confirmed:Boolean,done:(DocumentUiResult)->Unit):Boolean {
        if(!confirmed)return false
        return submit({
            val v=vault()
            val removed=v.deleteDocument(caseId,id,true)
            try{DocumentUiResult.Ready(v.list(caseId),removed=removed)}
            catch(_:Exception){DocumentUiResult.CommittedListUnavailable(removed=removed)}
        },done)
    }

    fun hide(){synchronized(gate){epoch++}}

    private fun submit(action:()->DocumentUiResult,done:(DocumentUiResult)->Unit):Boolean {
        val token=synchronized(gate){
            if(busy)return false
            busy=true;serial++;epoch to serial
        }
        try {
            worker.execute {
                // A queued operation that never started before closure is cancelled.
                val run=synchronized(gate){token.first==epoch}
                val result=if(run)try{action()}catch(_:Exception){DocumentUiResult.Failed}
                    else DocumentUiResult.Failed
                synchronized(gate){busy=false}
                try{deliver{
                    if(synchronized(gate){token.first==epoch&&token.second==serial})done(result)
                }}catch(_:Exception){/* Host unavailable: committed vault remains unchanged. */}
            }
        }catch(_:Exception){
            synchronized(gate){busy=false};return false
        }
        return true
    }
}
