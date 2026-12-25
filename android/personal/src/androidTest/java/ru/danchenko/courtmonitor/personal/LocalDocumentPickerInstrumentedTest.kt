package ru.danchenko.courtmonitor.personal

import android.app.Activity
import android.content.ClipData
import android.content.Intent
import android.net.Uri
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class LocalDocumentPickerInstrumentedTest {
    private val a=Uri.parse("content://fixture.provider/document/a")
    private val b=Uri.parse("content://fixture.provider/document/b")
    private fun selected(uri:Uri=a)=Intent().setData(uri).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    @Test fun pickerOnlyAllowsOneExplicitReadableDocument() {
        val intent=LocalDocumentFlow.pickerIntent()
        assertEquals(Intent.ACTION_OPEN_DOCUMENT,intent.action)
        assertTrue(intent.hasCategory(Intent.CATEGORY_OPENABLE))
        assertArrayEquals(arrayOf("application/pdf","image/png","image/jpeg"),intent.getStringArrayExtra(Intent.EXTRA_MIME_TYPES))
        assertFalse(intent.getBooleanExtra(Intent.EXTRA_ALLOW_MULTIPLE,true))
        assertEquals(Intent.FLAG_GRANT_READ_URI_PERMISSION,intent.flags)
        assertEquals(a,LocalDocumentFlow.selectedUri(Activity.RESULT_OK,selected()))
        assertNull(LocalDocumentFlow.selectedUri(Activity.RESULT_CANCELED,selected()))
        assertNull(LocalDocumentFlow.selectedUri(Activity.RESULT_OK,Intent().setData(a)))
        assertNull(LocalDocumentFlow.selectedUri(Activity.RESULT_OK,selected(Uri.parse("file:///fixture.pdf"))))
        assertNull(LocalDocumentFlow.selectedUri(Activity.RESULT_OK,selected(Uri.parse("https://fixture.invalid/a.pdf"))))
        assertNull(LocalDocumentFlow.selectedUri(Activity.RESULT_OK,selected().apply{
            clipData=ClipData.newRawUri("fixture",b)
        }))
        assertNull(LocalDocumentFlow.selectedUri(Activity.RESULT_OK,selected().apply{
            clipData=ClipData.newRawUri("fixture",a).apply{addItem(ClipData.Item(b))}
        }))
    }
}
