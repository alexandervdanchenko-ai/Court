package ru.danchenko.courtmonitor

import android.app.job.JobParameters
import android.app.job.JobService
import android.net.Network
import java.util.concurrent.Executors
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorPass
import ru.danchenko.courtmonitor.core.CommercialMonitorSingleRun

/**
 * No implementation exists in the current commercial application. A future
 * reviewed Application may implement this provider ONLY with independently
 * verified commercial authority/consent and isolated durable public registry,
 * not personal storage, PC sessions, relay/display status or untrusted extras.
 * It must construct the pass using the protected transaction seam, verified
 * Local scope and existing public parser. Do not register until accepted.
 */
internal interface CommercialMonitorRuntimeHost {
    // Checker must use the assigned network, not an implicit/default route.
    fun independentMonitorPass(network: Network): CommercialIndependentMonitorPass?
}

/**
 * Dormant lifecycle source: not registered in AndroidManifest, no invoker,
 * no scheduling, credentials, public court request, or data source today.
 * If no authenticated host exists the OS receives false, not a fake result.
 */
class CommercialIndependentMonitorJobService : JobService() {
    private val active=CommercialMonitorSingleRun<JobParameters>()
    private val worker=Executors.newSingleThreadExecutor()

    override fun onStartJob(params:JobParameters):Boolean {
        if(params.jobId!=CommercialIndependentMonitorGate.JOB_ID)return false
        val ticket=CommercialIndependentMonitorJobTicketCodec.decode(params.extras) ?:return false
        val host=application as? CommercialMonitorRuntimeHost ?:return false
        val network=CommercialMonitorJobNetwork.assigned(this,params) ?:return false
        val run=active.start(ticket,params) ?:return false
        return try{
            val task=worker.submit {
                try{
                    if(!run.isCancelled() && CommercialMonitorJobNetwork.usable(this,network)){
                        // Provider and protected storage are accessed only off
                        // the main thread. The pass rechecks scope each step.
                        host.independentMonitorPass(network)?.run(ticket) {
                            run.isCancelled() || !CommercialMonitorJobNetwork.usable(this,network)
                        }
                    }
                }catch(_:Exception){
                    // Fail closed; do not log case data, source details or token.
                }finally{
                    if(active.finish(run))jobFinished(params,false)
                }
            }
            run.attach(task)
            true
        }catch(_:Exception){active.finish(run);false}
    }

    override fun onStopJob(params:JobParameters):Boolean {
        if(params.jobId==CommercialIndependentMonitorGate.JOB_ID){
            val ticket=CommercialIndependentMonitorJobTicketCodec.decode(params.extras)
            if(ticket==null)active.destroy() else active.stop(ticket)
        }
        // No forced immediate retry; the periodic OS schedule and existing
        // per-case retry policy control the next opportunity if still allowed.
        return false
    }

    override fun onDestroy(){
        active.destroy()
        worker.shutdownNow()
        super.onDestroy()
    }
}
