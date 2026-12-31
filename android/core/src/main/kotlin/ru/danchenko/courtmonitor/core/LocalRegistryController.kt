package ru.danchenko.courtmonitor.core

import java.util.concurrent.Executor

sealed interface LocalRegistryUiResult {
    data class Ready(val state:LocalCaseRegistry):LocalRegistryUiResult
    data object Failed:LocalRegistryUiResult
}

/** A single injected worker and host dispatcher. No new thread, timer, poll,
 * PC connection or credential. Saved writes finish atomically even if a
 * screen is closed; their late callbacks cannot revive a hidden view.
 */
class LocalRegistryController(
    private val store:EncryptedLocalCaseRegistryStore,
    private val worker:Executor,
    private val deliver:(()->Unit)->Unit,
) {
    private val gate=Any()
    private var epoch=0L
    private var serial=0L
    private var busy=false

    fun open(done:(LocalRegistryUiResult)->Unit):Boolean=submit({store.openOrCreate()},done)
    fun reload(done:(LocalRegistryUiResult)->Unit):Boolean=submit({
        store.load() ?: throw LocalCaseRegistryException()
    },done)

    fun change(expectedGeneration:Long,edit:(LocalCaseRegistry)->LocalCaseRegistry,
               done:(LocalRegistryUiResult)->Unit):Boolean=
        submit({store.update(expectedGeneration,edit)},done)

    /** Host calls on privacy lock/pause/detach. No abrupt cancellation of writes. */
    fun hide() {
        synchronized(gate){epoch++}
    }

    private fun submit(action:()->LocalCaseRegistry,done:(LocalRegistryUiResult)->Unit):Boolean {
        val token=synchronized(gate){
            if(busy)return false
            busy=true;serial++
            epoch to serial
        }
        try {
            worker.execute {
                val result=try{LocalRegistryUiResult.Ready(action())}
                    catch(_:Exception){LocalRegistryUiResult.Failed}
                synchronized(gate){busy=false}
                try {
                    deliver {
                        val current=synchronized(gate){token.first==epoch && token.second==serial}
                        if(current)done(result)
                    }
                }catch(_:Exception){/* Host dispatcher no longer available. Data commit is unchanged. */}
            }
        }catch(_:Exception){
            synchronized(gate){busy=false}
            return false
        }
        return true
    }
}
