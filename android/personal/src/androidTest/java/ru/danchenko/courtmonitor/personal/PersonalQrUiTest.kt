package ru.danchenko.courtmonitor.personal

import android.Manifest
import android.content.ComponentName
import android.content.pm.PackageManager
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import androidx.test.core.app.ActivityScenario
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class PersonalQrUiTest {
    private fun findButton(view:View,label:String):Button? {
        if(view is Button && view.text.toString()==label)return view
        if(view is ViewGroup)for(i in 0 until view.childCount){
            findButton(view.getChildAt(i),label)?.let{return it}
        }
        return null
    }

    @Test fun scannerIsInternalAndCameraDeclared() {
        val ctx=ApplicationProvider.getApplicationContext<android.content.Context>()
        @Suppress("DEPRECATION")
        val info=ctx.packageManager.getActivityInfo(ComponentName(ctx,PersonalQrScanActivity::class.java),0)
        assertFalse(info.exported)
        @Suppress("DEPRECATION")
        val pkg=ctx.packageManager.getPackageInfo(ctx.packageName,PackageManager.GET_PERMISSIONS)
        assertTrue(pkg.requestedPermissions?.contains(Manifest.permission.CAMERA)==true)
    }

    @Test fun accountShowsScanAndManualEntryWithoutOpeningCamera() {
        ActivityScenario.launch(PersonalActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val root=activity.window.decorView
                assertNull(findButton(root,"Скачать для Windows — скоро"))
                val account=findButton(root,"Аккаунт")
                assertNotNull(account)
                account!!.performClick()
                val download=findButton(root,"Скачать для Windows — скоро")
                assertNotNull(download)
                assertFalse(download!!.isEnabled)
                assertFalse(download.isClickable)
                assertFalse(download.hasOnClickListeners())
                assertNotNull(findButton(root,"Сканировать QR-код с ПК"))
                assertNotNull(findButton(root,"Применить код"))
            }
        }
        // Do not open the camera or perform any real pairing in this test.
    }
}
