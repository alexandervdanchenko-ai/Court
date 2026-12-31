package ru.danchenko.courtmonitor.core

import java.util.concurrent.Future
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate.JobTicket

/** Process-local single active OS pass. Pending jobs, durable authorization
 * and record claims remain separately verified. A finished/stopped previous
 * worker cannot finish or cancel a replacement via its stale Run handle. */
class CommercialMonitorSingleRun<T> {
    class Run<T> internal constructor(val ticket:JobTicket,val payload:T){
        private val cancelled=AtomicBoolean(false)
        private val future=AtomicReference<Future<*>?>(null)
        fun isCancelled()=cancelled.get()
        fun attach(task:Future<*>) {
            check(future.compareAndSet(null,task))
            if(isCancelled()) task.cancel(true)
        }
        internal fun cancel(){
            cancelled.set(true)
            future.get()?.cancel(true)
        }
    }

    private val active=AtomicReference<Run<T>?>(null)
    fun start(ticket:JobTicket,payload:T):Run<T>? {
        val run=Run(ticket,payload)
        return if(active.compareAndSet(null,run))run else null
    }
    fun stop(ticket:JobTicket):Boolean {
        val run=active.get() ?:return false
        if(run.ticket!=ticket)return false
        // Fence the worker first: it must see cancellation even before the
        // active pointer is released. finish() suppresses a cancelled run.
        run.cancel()
        return active.compareAndSet(run,null)
    }
    /** Exactly one current owner may emit the OS completion, never after stop. */
    fun finish(run:Run<T>):Boolean=active.compareAndSet(run,null) && !run.isCancelled()
    fun destroy(){active.get()?.let { it.cancel();active.compareAndSet(it,null) }}
}
