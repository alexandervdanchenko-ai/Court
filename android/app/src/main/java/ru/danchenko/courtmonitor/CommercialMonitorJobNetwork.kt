package ru.danchenko.courtmonitor

import android.Manifest
import android.app.job.JobParameters
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build

/** OS metadata only; does not open a connection. Commercial manifest keeps
 * the service unregistered and permission absent until actual host acceptance.
 * On API28+ use the job-assigned Network; API26–27 lack that accessor and
 * the reviewed ANY constraint can use the current validated default network.
 */
internal object CommercialMonitorJobNetwork {
    fun permitted(context: Context): Boolean =
        context.checkSelfPermission(Manifest.permission.ACCESS_NETWORK_STATE)==PackageManager.PERMISSION_GRANTED

    fun assigned(context: Context,params: JobParameters):Network? {
        return try{
            if(!permitted(context))return null
            val manager=context.getSystemService(ConnectivityManager::class.java) ?:return null
            val network=if(Build.VERSION.SDK_INT>=28) params.network else manager.activeNetwork
            network?.takeIf{usable(context,it)}
        }catch(_:Exception){null}
    }
    fun usable(context:Context,network:Network):Boolean {
        return try{
            if(!permitted(context))return false
            val manager=context.getSystemService(ConnectivityManager::class.java) ?:return false
            // On API26–27 the approved default network must still be current;
            // on API28+ use the assigned network rather than another route.
            if(Build.VERSION.SDK_INT<28 && manager.activeNetwork!=network)return false
            val capabilities=manager.getNetworkCapabilities(network) ?:return false
            capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
                capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
        }catch(_:Exception){false}
    }
}
