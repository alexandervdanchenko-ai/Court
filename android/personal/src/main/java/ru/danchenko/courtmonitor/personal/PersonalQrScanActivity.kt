package ru.danchenko.courtmonitor.personal

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.os.Bundle
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import com.google.zxing.BarcodeFormat
import com.journeyapps.barcodescanner.BarcodeCallback
import com.journeyapps.barcodescanner.BarcodeResult
import com.journeyapps.barcodescanner.DecoratedBarcodeView
import com.journeyapps.barcodescanner.DefaultDecoderFactory

/**
 * Internal camera-only scanner; launched solely by a user action in PersonalActivity.
 * It never opens links, performs network requests, saves pictures or displays a QR's contents.
 */
class PersonalQrScanActivity : Activity() {
    companion object {
        const val REQUEST=4107
        const val EXTRA_CODE="ru.danchenko.courtmonitor.personal.PAIR_QR"
        private const val CAMERA_PERMISSION=4108
    }

    private lateinit var scanner:DecoratedBarcodeView
    private var foreground=false
    private var running=false
    private var finishedScan=false

    override fun onCreate(savedInstanceState:Bundle?) {
        val appearance=CourtAppearance.read(this)
        setTheme(appearance.theme(this))
        super.onCreate(savedInstanceState)
        WindowCompat.getInsetsController(window,window.decorView).apply{
            isAppearanceLightStatusBars=appearance==CourtAppearance.FLUENT_LIGHT
            isAppearanceLightNavigationBars=appearance==CourtAppearance.FLUENT_LIGHT
        }
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        WindowCompat.setDecorFitsSystemWindows(window,false)
        setResult(RESULT_CANCELED)
        if(!packageManager.hasSystemFeature(PackageManager.FEATURE_CAMERA_ANY)){
            finish();return
        }
        val ui=CourtUi(this)
        val panel=LinearLayout(this).apply {
            orientation=LinearLayout.VERTICAL
            setBackgroundColor(ui.header)
        }
        val header=LinearLayout(this).apply {
            orientation=LinearLayout.VERTICAL
            setPadding(ui.dp(16),ui.dp(14),ui.dp(16),ui.dp(14))
        }
        header.addView(TextView(this).apply {
            text="CourtMonitor"
            setTextColor(ui.headerBrand)
            textSize=12f
            typeface=ui.font(true)
        })
        header.addView(TextView(this).apply {
            text="Подключение телефона"
            setTextColor(ui.headerInk)
            textSize=22f
            typeface=ui.font(true)
        })
        header.addView(TextView(this).apply {
            text="Наведите камеру на QR-код подключения на ПК."
            setTextColor(ui.headerMuted);typeface=ui.font()
            textSize=14f
        })
        panel.addView(header)
        panel.addView(android.view.View(this).apply { setBackgroundColor(if(ui.fluent)ui.line else ui.brandLine) },LinearLayout.LayoutParams(-1,ui.dp(if(ui.fluent)1 else 3)))
        scanner=DecoratedBarcodeView(this).apply {
            barcodeView.decoderFactory=DefaultDecoderFactory(listOf(BarcodeFormat.QR_CODE))
            setStatusText("Только QR-код подключения")
        }
        panel.addView(scanner,LinearLayout.LayoutParams(-1,0,1f))
        val actions=LinearLayout(this).apply {
            orientation=LinearLayout.VERTICAL
            setBackgroundColor(ui.canvas)
            setPadding(ui.dp(16),ui.dp(10),ui.dp(16),ui.dp(10))
        }
        actions.addView(Button(this).apply {
            text="Отмена - ввести код вручную"
            ui.style(this,CourtUi.Action.SECONDARY)
            setOnClickListener{finish()}
        },LinearLayout.LayoutParams(-1,-2))
        panel.addView(actions)
        ViewCompat.setOnApplyWindowInsetsListener(panel){view,insets->
            val bars=insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            view.setPadding(bars.left,bars.top,bars.right,bars.bottom)
            insets
        }
        setContentView(panel)
        ViewCompat.requestApplyInsets(panel)
        scanner.decodeSingle(object:BarcodeCallback {
            override fun barcodeResult(result:BarcodeResult?) {
                if(!foreground || finishedScan)return
                val scan=result ?: return
                val raw=scan.text ?: return
                finishedScan=true;stopCamera()
                // Constrain the transferred value before it enters the parent.
                // Full format/endpoint validation belongs to PersonalReaderPair.
                if(scan.barcodeFormat==BarcodeFormat.QR_CODE &&
                   raw.startsWith("courtmon://pair-personal?") &&
                   raw.toByteArray(Charsets.UTF_8).size<=2048) {
                    setResult(RESULT_OK,Intent().putExtra(EXTRA_CODE,raw))
                }
                finish()
            }
        })
        if(checkSelfPermission(Manifest.permission.CAMERA)!=PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.CAMERA),CAMERA_PERMISSION)
        }
    }

    override fun onResume() {
        super.onResume()
        foreground=true
        startCameraIfAllowed()
    }

    override fun onPause() {
        foreground=false
        stopCamera()
        super.onPause()
    }

    override fun onDestroy() {
        foreground=false
        stopCamera()
        super.onDestroy()
    }

    override fun onRequestPermissionsResult(requestCode:Int,permissions:Array<out String>,grantResults:IntArray) {
        super.onRequestPermissionsResult(requestCode,permissions,grantResults)
        if(requestCode!=CAMERA_PERMISSION)return
        if(grantResults.firstOrNull()!=PackageManager.PERMISSION_GRANTED) {
            finish();return
        }
        startCameraIfAllowed()
    }

    private fun startCameraIfAllowed() {
        if(!foreground || running || finishedScan || isFinishing || !::scanner.isInitialized ||
            checkSelfPermission(Manifest.permission.CAMERA)!=PackageManager.PERMISSION_GRANTED)return
        try {
            scanner.resume()
            running=true
        }catch(_:Exception) {
            finish()
        }
    }
    private fun stopCamera() {
        if(::scanner.isInitialized && running) {
            running=false
            try { scanner.pause() } catch(_:Exception) {}
        }
    }
}
