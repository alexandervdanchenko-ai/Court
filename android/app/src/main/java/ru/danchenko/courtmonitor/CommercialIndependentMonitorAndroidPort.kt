package ru.danchenko.courtmonitor

import android.app.job.JobInfo
import android.app.job.JobScheduler
import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager
import ru.danchenko.courtmonitor.core.CommercialIndependentMonitorGate
import ru.danchenko.courtmonitor.core.CommercialMonitorSchedulerPort
import ru.danchenko.courtmonitor.core.CommercialPendingMonitorJob

/**
 * Dormant actual JobScheduler adapter. There is deliberately no registered
 * CommercialIndependentMonitorJobService today, and no invoker in the app.
 * Keep absent until verified commercial phone authority, durable consent and
 * the bounded real public monitor worker are jointly accepted.
 *
 * The future host instantiates this only under its lifecycle lock. Job extras
 * carry an opaque scope digest and consent generation, never a case or token.
 */
internal class CommercialIndependentMonitorAndroidPort(context: Context) : CommercialMonitorSchedulerPort {
    private val app = context.applicationContext
    private val component = ComponentName(app.packageName,
        "ru.danchenko.courtmonitor.CommercialIndependentMonitorJobService")
    private val scheduler: JobScheduler? get() = app.getSystemService(JobScheduler::class.java)
    private val id = CommercialIndependentMonitorGate.JOB_ID

    override fun inspect(): CommercialPendingMonitorJob {
        return try {
            val os = scheduler ?: return CommercialPendingMonitorJob.Unavailable
            val job = os.getPendingJob(id) ?: return CommercialPendingMonitorJob.Missing
            if (job.service != component) return CommercialPendingMonitorJob.Foreign
            val ticket = CommercialIndependentMonitorJobTicketCodec.decode(job.extras)
            if (ticket == null ||
                !job.isPeriodic || job.isPersisted || job.intervalMillis != ticket.intervalMinutes*60_000L ||
                job.networkType != JobInfo.NETWORK_TYPE_ANY ||
                !job.isRequireBatteryNotLow || !job.isRequireStorageNotLow ||
                job.backoffPolicy != JobInfo.BACKOFF_POLICY_EXPONENTIAL ||
                job.initialBackoffMillis != CommercialIndependentMonitorGate.MIN_BACKOFF_SECONDS*1000L)
                CommercialPendingMonitorJob.OwnedMalformed
            else CommercialPendingMonitorJob.Owned(ticket)
        } catch (_:Exception) { CommercialPendingMonitorJob.Unavailable }
    }

    override fun replaceOwned(spec: CommercialIndependentMonitorGate.JobSpec):Boolean {
        return try {
            // Required-network jobs need ACCESS_NETWORK_STATE on Android 14+.
            // Deliberately fail closed while the dormant manifest lacks it.
            if (!CommercialMonitorJobNetwork.permitted(app)) return false
            // No scheduling while service isn't deliberately implemented and
            // registered. Check exact component, permission, and export policy.
            val info = app.packageManager.getServiceInfo(component,0)
            if (!info.enabled || info.exported || info.permission != "android.permission.BIND_JOB_SERVICE")
                return false
            val os = scheduler ?: return false
            val ticket=spec.ticket
            val extras=CommercialIndependentMonitorJobTicketCodec.encode(ticket) ?: return false
            if (!ownedOrMissing(inspect())) return false
            val job=JobInfo.Builder(id,component)
                .setPeriodic(spec.intervalMillis)
                .setPersisted(false)
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setRequiresBatteryNotLow(true)
                .setRequiresStorageNotLow(true)
                .setBackoffCriteria(spec.exponentialBackoffMillis,JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                .setExtras(extras)
                .build()
            os.schedule(job)==JobScheduler.RESULT_SUCCESS
        } catch (_:PackageManager.NameNotFoundException) {
            false
        } catch (_:Exception) { false }
    }

    override fun cancelOwned():Boolean {
        return try {
            val os=scheduler ?: return false
            when(inspect()) {
                CommercialPendingMonitorJob.Missing -> true
                is CommercialPendingMonitorJob.Owned,CommercialPendingMonitorJob.OwnedMalformed -> {
                    os.cancel(id)
                    true
                }
                else -> false
            }
        } catch (_:Exception) { false }
    }

    private fun ownedOrMissing(state:CommercialPendingMonitorJob):Boolean =
        state==CommercialPendingMonitorJob.Missing ||
            state==CommercialPendingMonitorJob.OwnedMalformed ||
            state is CommercialPendingMonitorJob.Owned

}
