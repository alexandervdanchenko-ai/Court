package ru.danchenko.courtmonitor

import android.content.Context
import android.os.SystemClock
import android.util.AtomicFile
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.security.KeyStore
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import ru.danchenko.courtmonitor.core.PairInfo

@RunWith(AndroidJUnit4::class)
class AndroidActivationUiTest {
    private lateinit var context: Context
    private lateinit var pairingFile: File

    @Before
    fun setUp() {
        context = ApplicationProvider.getApplicationContext()
        pairingFile = File(context.noBackupFilesDir, "pairing/state-v1.bin")
        clearPairing()
    }

    @After
    fun tearDown() = clearPairing()

    @Test
    fun activationScreenRejectsInvalidCodeWithoutPersistingSecrets() {
        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                assertEquals(View.VISIBLE, activity.findViewById<View>(R.id.activation_group).visibility)
                assertEquals(View.GONE, activity.findViewById<View>(R.id.paired_group).visibility)
                val input = activity.findViewById<EditText>(R.id.pair_code_input)
                input.setText("invalid-secret-code")

                activity.findViewById<Button>(R.id.activate_button).performClick()

                assertEquals("", input.text.toString())
                val message = activity.findViewById<TextView>(R.id.operation_status).text.toString()
                assertTrue(message.contains("Код подключения не распознан"))
                assertFalse(message.contains("invalid-secret-code"))
            }
            val state = AndroidPairingStoreFactory.create(context).load()!!
            assertFalse(state.isPaired)
        }
    }

    @Test
    fun pairedScreenResetRotatesNodeAfterExplicitConfirmation() {
        val store = AndroidPairingStoreFactory.create(context)
        val original = store.savePairing(PairInfo.parse(RELAY_PAIR))

        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                assertEquals(View.GONE, activity.findViewById<View>(R.id.activation_group).visibility)
                assertEquals(View.VISIBLE, activity.findViewById<View>(R.id.paired_group).visibility)
                assertEquals(View.VISIBLE, activity.findViewById<View>(R.id.sync_button).visibility)
                assertEquals(
                    context.getString(R.string.paired_access_refresh),
                    activity.findViewById<TextView>(R.id.operation_status).text.toString(),
                )

                activity.findViewById<Button>(R.id.reset_button).performClick()

                val dialog = activity.resetDialog
                assertNotNull(dialog)
                assertTrue(dialog!!.isShowing)
                dialog.getButton(android.app.AlertDialog.BUTTON_POSITIVE).performClick()
            }
            awaitReset(scenario)
        }

        val reset = store.load()!!
        assertFalse(reset.isPaired)
        assertEquals(original.installId, reset.installId)
        assertNotEquals(original.nodeId, reset.nodeId)
    }

    @Test
    fun wifiOnlyPairingDoesNotExposeRelaySyncControl() {
        val store = AndroidPairingStoreFactory.create(context)
        store.savePairing(PairInfo.parse(WIFI_PAIR), WIFI_TOKEN)

        ActivityScenario.launch(MainActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                assertEquals(View.VISIBLE, activity.findViewById<View>(R.id.paired_group).visibility)
                assertEquals(View.GONE, activity.findViewById<View>(R.id.sync_button).visibility)
            }
        }
    }

    private fun awaitReset(scenario: ActivityScenario<MainActivity>) {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        var completed = false
        repeat(100) {
            instrumentation.waitForIdleSync()
            scenario.onActivity { activity ->
                completed = activity.findViewById<View>(R.id.activation_group).visibility == View.VISIBLE &&
                    activity.findViewById<View>(R.id.operation_progress).visibility == View.GONE
            }
            if (completed) return
            SystemClock.sleep(50)
        }
        assertTrue("Подтверждённый reset не завершился за 5 секунд", completed)
    }

    private fun clearPairing() {
        AtomicFile(pairingFile).delete()
        KeyStore.getInstance("AndroidKeyStore").apply {
            load(null)
            deleteEntry(AndroidKeystorePairingCipher.DEFAULT_ALIAS)
        }
    }

    companion object {
        private const val RELAY_PAIR = "courtmon://pair?v=2&k=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8" +
            "&r=https%3A%2F%2Frelay.example%3A8443%2Froot&a=activation-secret"
        private const val WIFI_PAIR = "courtmon://pair?v=2&k=AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8" +
            "&h=https%3A%2F%2Flocal.test%3A9443&o=00112233445566778899aabbccddeeff" +
            "&fp=abababababababababababababababababababababababababababababababab&n=pc-fixture"
        private const val WIFI_TOKEN = "wifi-pair-token-secret-never-log-32"
    }
}
