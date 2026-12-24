package ru.danchenko.courtmonitor.personal

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.os.UserManager
import android.os.PersistableBundle
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import ru.danchenko.courtmonitor.core.*

/** Only exact entries in the personal LOCAL registry; no PC login/session, no
 * court account, private notes, documents or party names travel to this worker. */
internal data class BackgroundChoice(val id:String,val case:PersonalReaderCase,val selected:Boolean)
internal data class BackgroundSettings(val registryId:String,val generation:Long,val enabled:Boolean,
    val scheduled:Boolean,val interval:Int,val choices:List<BackgroundChoice>,val manualOnly:Int,
    val continuationPending:Boolean,val progress:IndependentMonitorContinuationPolicy.Progress)

internal sealed interface ManualCheckResult {
    data class Completed(val status:PublicCourtStatus):ManualCheckResult
    data class Wait(val epochSeconds:Long):ManualCheckResult
    data object Blocked:ManualCheckResult
    data object Changed:ManualCheckResult
}

internal object IndependentMonitorRuntime {
    const val JOB_ID=0x434d31 // unique personal periodic background monitor
    private const val CONTINUATION_A=0x434d32
    private const val CONTINUATION_B=0x434d33
    private val continuationIds=setOf(CONTINUATION_A,CONTINUATION_B)
    private const val SERIAL="serial"
    private const val ROUND_START="roundStart"
    private const val ROUND_END="roundEnd"
    private const val NOT_BEFORE="notBefore"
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
            registry.active().size-supported.size,
            continuationIds.any{scheduler(context).getPendingJob(it)!=null},
            IndependentMonitorContinuationPolicy.progress(record,supported.map{it.case},now()))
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
            }finally{scheduler(context).cancel(JOB_ID);cancelContinuations(context)}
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
            cancelContinuations(context)
            try {
                val job=JobInfo.Builder(JOB_ID,ComponentName(context,IndependentMonitorJobService::class.java))
                    .setPeriodic(interval*60_000L).setPersisted(true)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setRequiresBatteryNotLow(true).setRequiresStorageNotLow(true).build()
                if(scheduler(context).schedule(job)!=JobScheduler.RESULT_SUCCESS)throw IllegalStateException("OS job rejected")
            }catch(error:Exception){
                scheduler(context).cancel(JOB_ID);cancelContinuations(context)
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
            require(IndependentMonitorPolicy.matches(record.schedule,case))
            store.save(record.copy(schedule=IndependentMonitorPolicy.resume(record.schedule,requireNotNull(case.caseRef),true,now())))
        }
    }

    private fun cancelContinuations(context:Context){continuationIds.forEach{scheduler(context).cancel(it)}}
    fun cancelContinuation(context:Context,id:Int){if(id in continuationIds)scheduler(context).cancel(id)}
    fun isContinuation(id:Int)=id in continuationIds
    fun continuation(params:JobParameters):IndependentMonitorContinuation? {
        if(!isContinuation(params.jobId))return null
        val x=params.extras
        if(!setOf(SERIAL,ROUND_START,ROUND_END,NOT_BEFORE).all{x.containsKey(it)})return null
        return IndependentMonitorContinuation(x.getLong(SERIAL),IndependentMonitorRound(x.getLong(ROUND_START),x.getLong(ROUND_END)),x.getLong(NOT_BEFORE))
    }

    /** Schedule at most one different one-shot ID; do not replace the running
     * job. Non-persisted continuation expires on reboot; periodic job survives.
     * Re-read exact encrypted scope and serial under same disable/config gate. */
    fun scheduleContinuation(context:Context,request:IndependentMonitorContinuation,fromJob:Int,cancelled:()->Boolean):Int?=guarded {
        if(cancelled())return@guarded null
        val registry=registry(context) ?:return@guarded null
        val record=independentMonitorStore(context).load()?.takeIf{it.registryId==registry.registryId} ?:return@guarded null
        if(record.schedule.serial!=request.serial)return@guarded null
        val stamp=now()
        val next=IndependentMonitorContinuationPolicy.afterBudget(record.schedule,cases(registry),request.round,stamp) ?:return@guarded null
        if(cancelled())return@guarded null
        val target=if(fromJob==CONTINUATION_A)CONTINUATION_B else CONTINUATION_A
        // The same scope cannot have an additional pending continuation. A
        // periodic wake supersedes a pending old round, without touching itself.
        continuationIds.filter{it!=fromJob}.forEach{scheduler(context).cancel(it)}
        val extras=PersistableBundle().apply{
            putLong(SERIAL,next.serial);putLong(ROUND_START,next.round.startedAt)
            putLong(ROUND_END,next.round.expiresAt);putLong(NOT_BEFORE,next.notBefore)
        }
        val job=JobInfo.Builder(target,ComponentName(context,IndependentMonitorJobService::class.java))
            .setMinimumLatency((next.notBefore-stamp)*1000L).setExtras(extras)
            .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
            .setRequiresBatteryNotLow(true).setRequiresStorageNotLow(true).build()
        if(cancelled())return@guarded null
        if(scheduler(context).schedule(job)!=JobScheduler.RESULT_SUCCESS)return@guarded null
        if(cancelled()){scheduler(context).cancel(target);null}else target
    }

    private data class Work(val claim:IndependentMonitorClaim,val case:PersonalReaderCase,val prior:PublicCourtObservation?)
    /** Explicit foreground user action. A single shared persisted lease owns
     * both manual and OS runs; no schedule/job is enabled here. */
    fun checkNow(context:Context,id:String,expectedRevision:Long):ManualCheckResult {
        if(context.getSystemService(UserManager::class.java)?.isUserUnlocked!=true)return ManualCheckResult.Blocked
        val admission=guarded {

            val registry=registry(context) ?:return@guarded ManualCheckResult.Changed
            val row=registry.find(id)?.takeIf{it.revision==expectedRevision} ?:return@guarded ManualCheckResult.Changed
            if(row.publicIdentityCheckedAt==null && row.pc==null)return@guarded ManualCheckResult.Blocked
            val case=registry.monitorCandidate(id)?.takeIf(PublicCourtMonitor::support) ?:return@guarded ManualCheckResult.Blocked
            val store=independentMonitorStore(context)
            val old=store.load()?.takeIf{it.registryId==registry.registryId} ?:IndependentMonitorRecord.create(registry.registryId)
            val (next,step)=old.claimManual(case,true,now())
            if(next!=old)store.save(next)
            when(val decision=step.decision){
                is IndependentMonitorDecision.Check->Work(decision.claim,decision.case,next.previous(decision.case))
                is IndependentMonitorDecision.RetryAfter->return@guarded ManualCheckResult.Wait(decision.epochSeconds)
                else->return@guarded ManualCheckResult.Blocked
            }
        }
        if(admission is ManualCheckResult)return admission;val work=admission as Work
        if(Thread.currentThread().isInterrupted)return ManualCheckResult.Changed
        val result=try{PublicCourtMonitor.check(work.case,work.prior,now=work.claim.startedAt)}
            catch(_:Exception){PublicCourtResult(PublicCourtStatus.UNAVAILABLE,work.prior)}
        if(Thread.currentThread().isInterrupted)return ManualCheckResult.Changed
        return guarded {
            val registry=registry(context) ?:return@guarded ManualCheckResult.Changed
            val row=registry.find(id)?.takeIf{it.revision==expectedRevision} ?:return@guarded ManualCheckResult.Changed
            val fresh=registry.monitorCandidate(row.id) ?:return@guarded ManualCheckResult.Changed
            val store=independentMonitorStore(context)
            val current=store.load()?.takeIf{it.registryId==registry.registryId} ?:return@guarded ManualCheckResult.Changed
            val stamp=now()
            if(current.schedule.active!=work.claim || !IndependentMonitorPolicy.matches(current.schedule,fresh) || stamp>=work.claim.expiresAt)
                return@guarded ManualCheckResult.Changed
            store.save(current.complete(work.claim,work.case,result,stamp))
            ManualCheckResult.Completed(result.status)
        }
    }
    /** One bounded pass. Every claim is atomically saved before public GET;
     * compare current scope/registry again before committing any observation. */
    fun runPass(context:Context,request:IndependentMonitorContinuation?,cancelled:()->Boolean):IndependentMonitorContinuation? {
        if(context.getSystemService(UserManager::class.java)?.isUserUnlocked!=true)return null
        fun stopped()=cancelled() || Thread.currentThread().isInterrupted
        var budget=IndependentMonitorBudget(now())
        var round:IndependentMonitorRound?=request?.round
        var first=true
        while(!stopped()){
            var wait:Long?=null
            var following:IndependentMonitorContinuation?=null
            val work:Work?=guarded {
                if(stopped())return@guarded null
                val registry=registry(context) ?:return@guarded null
                val store=independentMonitorStore(context)
                val old=store.load()?.takeIf{it.registryId==registry.registryId} ?:return@guarded null
                val stamp=now()
                if(first){
                    if(request!=null && !IndependentMonitorContinuationPolicy.mayStart(old.schedule,request,stamp))return@guarded null
                    round=round ?:IndependentMonitorContinuationPolicy.start(stamp,old.schedule.intervalMinutes)
                    first=false
                }
                val window=round ?:return@guarded null
                if(!IndependentMonitorContinuationPolicy.valid(window,stamp,old.schedule.intervalMinutes))return@guarded null
                val candidates=cases(registry)
                val (next,step)=old.claim(candidates,budget,stamp)
                if(old!=next)store.save(next)
                budget=step.budget
                when(val action=step.decision){
                    is IndependentMonitorDecision.Check->Work(action.claim,action.case,next.previous(action.case))
                    is IndependentMonitorDecision.RetryAfter->{wait=action.epochSeconds;null}
                    IndependentMonitorDecision.EndPass->{
                        following=IndependentMonitorContinuationPolicy.afterBudget(next.schedule,candidates,window,stamp);null
                    }
                    else->null
                }
            }
            if(work==null){
                // Only a short same-host courtesy delay stays within this pass.
                // All future/backoff deadlines return control to the OS scheduler.
                if(following!=null && !stopped())return following
                val delay=(wait ?:return null)-now()
                if(delay !in 1..5)return null
                try{Thread.sleep(delay*1000L)}catch(_:InterruptedException){Thread.currentThread().interrupt();return null}
                continue
            }
            if(stopped())return null
            // No lock over slow HTTP. An explicit disable cancels the JobService;
            // one already claimed request may finish, but stale output is dropped.
            val result=PublicCourtMonitor.check(work.case,work.prior,now=work.claim.startedAt)
            if(stopped())return null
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
        return null
    }
}

/** Android OS starts this only after explicit persisted activation. No alarm,
 * foreground-service permission, background wake lock or bespoke timer. */
class IndependentMonitorJobService:JobService() {
    private class Run(val params:JobParameters){
        val cancelled=AtomicBoolean(false)
        @Volatile var future:Future<*>?=null
        @Volatile var nextJob:Int?=null
    }
    private val active=AtomicReference<Run?>(null)
    private val worker=Executors.newSingleThreadExecutor()
    override fun onStartJob(params:JobParameters):Boolean {
        if(params.jobId!=IndependentMonitorRuntime.JOB_ID && !IndependentMonitorRuntime.isContinuation(params.jobId))return false
        val request=IndependentMonitorRuntime.continuation(params)
        if(IndependentMonitorRuntime.isContinuation(params.jobId) && request==null)return false
        val run=Run(params)
        if(!active.compareAndSet(null,run))return false
        return try{
            run.future=worker.submit {
                try{
                    val next=IndependentMonitorRuntime.runPass(applicationContext,request){run.cancelled.get()}
                    if(next!=null && !run.cancelled.get() && active.get()===run){
                        val id=IndependentMonitorRuntime.scheduleContinuation(applicationContext,next,params.jobId){run.cancelled.get()}
                        run.nextJob=id
                        if(run.cancelled.get() && id!=null)IndependentMonitorRuntime.cancelContinuation(applicationContext,id)
                    }
                }catch(_:Exception){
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
            run.nextJob?.let{IndependentMonitorRuntime.cancelContinuation(applicationContext,it)}
        }
        // Periodic job retains its normal OS schedule, no tight immediate retry.
        return false
    }
    override fun onDestroy(){
        active.getAndSet(null)?.let{run->run.cancelled.set(true);run.future?.cancel(true)
            run.nextJob?.let{IndependentMonitorRuntime.cancelContinuation(applicationContext,it)}}
        worker.shutdownNow()
        super.onDestroy()
    }
}
