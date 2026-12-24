package ru.danchenko.courtmonitor.personal

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.os.UserManager
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import ru.danchenko.courtmonitor.core.*

/** Only exact entries in the personal LOCAL registry; no PC login/session, no
 * court account, private notes, documents or party names travel to this worker. */
internal data class BackgroundChoice(val id:String,val case:PersonalReaderCase,val selected:Boolean)
internal data class BackgroundSettings(val registryId:String,val generation:Long,val enabled:Boolean,
    val scheduled:Boolean,val interval:Int,val choices:List<BackgroundChoice>,val manualOnly:Int)

internal object IndependentMonitorRuntime {
    private const val JOB_ID=0x434d31 // unique personal background monitor
    private val gate=Any()
    private fun now()=System.currentTimeMillis()/1000
    private fun scheduler(context:Context)=requireNotNull(context.getSystemService(JobScheduler::class.java))
    private fun <T> guarded(action:()->T):T=synchronized(localRegistryDocumentGate){synchronized(gate){action()}}
    private fun registry(context:Context)=localRegistryStore(context).load()
    private fun cases(registry:LocalCaseRegistry)=registry.active().mapNotNull{registry.monitorCandidate(it.id)}
        .filter(PublicCourtMonitor::support)
    private fun settings(context:Context,registry:LocalCaseRegistry,record:IndependentMonitorRecord):BackgroundSettings{
        val supported=registry.active().mapNotNull{row->registry.monitorCandidate(row.id)?.takeIf(PublicCourtMonitor::support)
            ?.let{BackgroundChoice(row.id,it,IndependentMonitorPolicy.selected(record.schedule,it))}}
        return BackgroundSettings(registry.registryId,registry.generation,record.schedule.enabled,
            scheduler(context).getPendingJob(JOB_ID)!=null,record.schedule.intervalMinutes,supported,
            registry.active().size-supported.size)
    }
    fun settings(context:Context):BackgroundSettings=guarded {
        val registry=requireNotNull(registry(context))
        val stored=independentMonitorStore(context).load()
        val record=stored?.takeIf{it.registryId==registry.registryId} ?:IndependentMonitorRecord.create(registry.registryId)
        settings(context,registry,record)
    }
    /** Disable always cancels the OS job even if the registry is unreadable.
     * A corrupt store fails closed: the service never runs any check from it. */
    fun disable(context:Context){
        guarded {
            try{
                val store=independentMonitorStore(context)
                store.load()?.let{store.save(it.configure(emptyList(),false,true,it.schedule.intervalMinutes,now()))}
            }finally{scheduler(context).cancel(JOB_ID)}
        }
    }
    fun configure(context:Context,expectedId:String,expectedGeneration:Long,selected:Set<String>,interval:Int) {
        guarded {
            val current=requireNotNull(registry(context))
            require(current.registryId==expectedId && current.generation==expectedGeneration && selected.isNotEmpty())
            val selectedCases=selected.map{id->requireNotNull(current.monitorCandidate(id)).also{require(PublicCourtMonitor.support(it))}}
            val store=independentMonitorStore(context)
            val old=store.load()?.takeIf{it.registryId==current.registryId} ?:IndependentMonitorRecord.create(current.registryId)
            val next=old.configure(selectedCases,true,true,interval,now())
            store.save(next) // fail closed: persist explicit scope first
            try {
                val job=JobInfo.Builder(JOB_ID,ComponentName(context,IndependentMonitorJobService::class.java))
                    .setPeriodic(interval*60_000L).setPersisted(true)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setRequiresBatteryNotLow(true).setRequiresStorageNotLow(true).build()
                if(scheduler(context).schedule(job)!=JobScheduler.RESULT_SUCCESS)throw IllegalStateException("OS job rejected")
            }catch(error:Exception){
                scheduler(context).cancel(JOB_ID)
                store.save(next.configure(emptyList(),false,true,interval,now()))
                throw error
            }
        }
    }

    /** Read last-known public findings only if the current case identity still
     * matches. No disk result can be shown for a removed/changed case. */
    fun finding(context:Context,id:String):LocalMonitorEntry?=guarded {
        val registry=registry(context) ?:return@guarded null
        val case=registry.monitorCandidate(id) ?:return@guarded null
        val record=independentMonitorStore(context).load()?.takeIf{it.registryId==registry.registryId} ?:return@guarded null
        record.finding(case)
    }
    /** Read-only local calendar projection; no authentication or network. */
    fun calendar(context:Context):List<IndependentCalendarEntry> = guarded {
        val registry=registry(context) ?:return@guarded emptyList()
        val record=independentMonitorStore(context).load() ?:return@guarded emptyList()
        IndependentCalendarProjection.project(registry,record)
    }
    fun resume(context:Context,id:String){
        guarded {
            val registry=requireNotNull(registry(context))
            val case=requireNotNull(registry.monitorCandidate(id))
            val store=independentMonitorStore(context)
            val record=requireNotNull(store.load()).also{require(it.registryId==registry.registryId)}
            require(IndependentMonitorPolicy.selected(record.schedule,case))
            store.save(record.copy(schedule=IndependentMonitorPolicy.resume(record.schedule,requireNotNull(case.caseRef),true,now())))
        }
    }

    private data class Work(val claim:IndependentMonitorClaim,val case:PersonalReaderCase,val prior:PublicCourtObservation?)
    /** One bounded pass. Every claim is atomically saved before public GET;
     * compare current scope/registry again before committing any observation. */
    fun runPass(context:Context,cancelled:()->Boolean){
        if(context.getSystemService(UserManager::class.java)?.isUserUnlocked!=true)return
        fun stopped()=cancelled() || Thread.currentThread().isInterrupted
        var budget=IndependentMonitorBudget(now())
        while(!stopped()){
            var wait:Long?=null
            val work:Work?=guarded {
                if(stopped())return@guarded null
                val registry=registry(context) ?:return@guarded null
                val store=independentMonitorStore(context)
                val old=store.load()?.takeIf{it.registryId==registry.registryId} ?:return@guarded null
                val (next,step)=old.claim(cases(registry),budget,now())
                if(old!=next)store.save(next)
                budget=step.budget
                when(val action=step.decision){
                    is IndependentMonitorDecision.Check->Work(action.claim,action.case,next.previous(action.case))
                    is IndependentMonitorDecision.RetryAfter->{wait=action.epochSeconds;null}
                    else->null
                }
            }
            if(work==null){
                // Only a short same-host courtesy delay stays within this pass.
                // All future/backoff deadlines return control to the OS scheduler.
                val delay=(wait ?:return)-now()
                if(delay !in 1..5)return
                try{Thread.sleep(delay*1000L)}catch(_:InterruptedException){Thread.currentThread().interrupt();return}
                continue
            }
            if(stopped())return
            // No lock over slow HTTP. An explicit disable cancels the JobService;
            // one already claimed request may finish, but stale output is dropped.
            val result=PublicCourtMonitor.check(work.case,work.prior,now=work.claim.startedAt)
            if(stopped())return
            guarded {
                if(stopped())return@guarded
                val registry=registry(context) ?:return@guarded
                val store=independentMonitorStore(context)
                val current=store.load()?.takeIf{it.registryId==registry.registryId} ?:return@guarded
                if(current.schedule.active!=work.claim || !current.schedule.enabled)return@guarded
                val fresh=cases(registry).singleOrNull{it.caseRef==work.claim.ref} ?:return@guarded
                if(!IndependentMonitorPolicy.selected(current.schedule,fresh))return@guarded
                val completed=now()
                if(completed>=work.claim.expiresAt)return@guarded
                store.save(current.complete(work.claim,work.case,result,completed))
            }
        }
    }
}

/** Android OS starts this only after explicit persisted activation. No alarm,
 * foreground-service permission, background wake lock or bespoke timer. */
class IndependentMonitorJobService:JobService() {
    private class Run(val params:JobParameters){
        val cancelled=AtomicBoolean(false)
        @Volatile var future:Future<*>?=null
    }
    private val active=AtomicReference<Run?>(null)
    private val worker=Executors.newSingleThreadExecutor()
    override fun onStartJob(params:JobParameters):Boolean {
        val run=Run(params)
        if(!active.compareAndSet(null,run))return false
        return try{
            run.future=worker.submit {
                try{IndependentMonitorRuntime.runPass(applicationContext){run.cancelled.get()}}catch(_:Exception){
                    // Private corrupt/locked state, unavailable court or interrupted
                    // worker fails closed; no raw exception or case data logged.
                }finally{if(active.compareAndSet(run,null))jobFinished(params,false)}
            }
            true
        }catch(_:Exception){active.compareAndSet(run,null);false}
    }
    override fun onStopJob(params:JobParameters):Boolean {
        val run=active.get()
        if(run!=null && run.params.jobId==params.jobId && active.compareAndSet(run,null)){
            run.cancelled.set(true);run.future?.cancel(true)
        }
        // Periodic job retains its normal OS schedule, no tight immediate retry.
        return false
    }
    override fun onDestroy(){
        active.getAndSet(null)?.let{it.cancelled.set(true);it.future?.cancel(true)}
        worker.shutdownNow()
        super.onDestroy()
    }
}
