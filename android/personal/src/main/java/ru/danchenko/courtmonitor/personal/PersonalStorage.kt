package ru.danchenko.courtmonitor.personal

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import ru.danchenko.courtmonitor.core.EncryptedPersonalReaderStore
import ru.danchenko.courtmonitor.core.EncryptedLocalMonitorStore
import ru.danchenko.courtmonitor.core.PairingCipher
import ru.danchenko.courtmonitor.core.PersonalReaderStorage

/** Dedicated commercial app identity and key alias. No shared legacy files. */
private class AndroidPersonalCipher(private val alias:String="courtmonitor.personal.v3.reader",
    private val maximum:Int=8192) : PairingCipher {
    private val store=KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun existing():SecretKey=(store.getKey(alias,null) as? SecretKey)
        ?: throw IOException("personal key unavailable")

    @Synchronized private fun keyForSeal():SecretKey {
        if (store.containsAlias(alias)) return existing()
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true).build())
        }.generateKey()
    }

    override fun seal(plaintext:ByteArray):ByteArray {
        val c=Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.ENCRYPT_MODE,keyForSeal())
        if (c.iv.size!=12) throw IOException("unexpected IV")
        return c.iv+c.doFinal(plaintext)
    }

    override fun open(blob:ByteArray):ByteArray {
        if(blob.size !in 28..maximum) throw IOException("invalid encrypted record")
        val c=Cipher.getInstance("AES/GCM/NoPadding")
        c.init(Cipher.DECRYPT_MODE,existing(),GCMParameterSpec(128,blob.copyOfRange(0,12)))
        return c.doFinal(blob,12,blob.size-12)
    }

    @Synchronized fun deleteKey() {
        if(store.containsAlias(alias))store.deleteEntry(alias)
        if(store.containsAlias(alias)) throw IOException("key deletion unconfirmed")
    }
}

private class AndroidPersonalStorage(context:Context,private val cipher:AndroidPersonalCipher,
    folder:String="personal-v3",filename:String="reader.bin",private val maximum:Int=8192):PersonalReaderStorage {
    private val root=File(context.noBackupFilesDir,folder).apply {
        if(!isDirectory && !mkdirs()) throw IOException("private directory unavailable")
    }
    private val file=AtomicFile(File(root,filename))

    override fun read():ByteArray? {
        val path=file.baseFile
        if(!path.exists() && !File(path.path+".bak").exists())return null
        file.openRead().use { input ->
            val output=ByteArrayOutputStream()
            val buffer=ByteArray(4096)
            while(true) {
                val n=input.read(buffer)
                if(n<0)break
                if(output.size()+n>maximum)throw IOException("record too large")
                output.write(buffer,0,n)
            }
            return output.toByteArray()
        }
    }

    override fun write(blob:ByteArray) {
        if(blob.size !in 28..maximum)throw IOException("record too large")
        val stream=file.startWrite()
        try {
            stream.write(blob);stream.fd.sync()
            file.finishWrite(stream)
        } catch(error:Exception) {
            file.failWrite(stream);throw error
        }
    }

    override fun delete() {
        // Revoke local decryptability first, but still try both operations if
        // Keystore reports an error. Never present an unconfirmed disconnect.
        var keyRemoved=false
        try { cipher.deleteKey();keyRemoved=true } catch(_:Exception) { }
        file.delete()
        val path=file.baseFile
        if(!keyRemoved || path.exists() || File(path.path+".bak").exists() || File(path.path+".new").exists())
            throw IOException("personal deletion unconfirmed")
    }
}

internal fun personalStore(context:Context):EncryptedPersonalReaderStore {
    val cipher=AndroidPersonalCipher()
    return EncryptedPersonalReaderStore(AndroidPersonalStorage(context,cipher),cipher)
}

/** Distinct OS-protected key and file. Deleting a PC pairing alone does not erase
 * explicitly selected autonomous public cases; explicit user removal does. */
internal fun localMonitorStore(context:Context):EncryptedLocalMonitorStore {
    val max=EncryptedLocalMonitorStore.MAX_ENCRYPTED_BYTES
    val cipher=AndroidPersonalCipher("courtmonitor.local-monitor.v1",max)
    return EncryptedLocalMonitorStore(AndroidPersonalStorage(context,cipher,"local-monitor-v1","monitor.bin",max),cipher)
}

/** LAN owner's last-good registry cache. Distinct from pairing and selected
 * autonomous records, so clearing one never exposes or decrypts another. */
internal fun localSnapshotStorage(context:Context):Pair<PersonalReaderStorage,PairingCipher> {
    val max=4*1024*1024
    val cipher=AndroidPersonalCipher("courtmonitor.local-snapshot.v1",max)
    return AndroidPersonalStorage(context,cipher,"local-snapshot-v1","snapshot.bin",max) to cipher
}

/** Personal calendar is independent of PC pairing: own local records survive
 * disconnection. Explicit calendar erasure destroys its distinct key and file. */
internal fun localCalendarStore(context:Context):ru.danchenko.courtmonitor.core.EncryptedPersonalCalendarStore {
    val max=ru.danchenko.courtmonitor.core.EncryptedPersonalCalendarStore.MAX_ENCRYPTED_BYTES
    val cipher=AndroidPersonalCipher("courtmonitor.local-calendar.v1",max)
    return ru.danchenko.courtmonitor.core.EncryptedPersonalCalendarStore(
        AndroidPersonalStorage(context,cipher,"local-calendar-v1","calendar.bin",max),cipher)
}

/** Explicit local case registry; distinct key/file, never overwritten by PC cache. */
internal fun localRegistryStore(context:Context):ru.danchenko.courtmonitor.core.EncryptedLocalCaseRegistryStore {
    val max=ru.danchenko.courtmonitor.core.EncryptedLocalCaseRegistryStore.MAX_ENCRYPTED_BYTES
    val cipher=AndroidPersonalCipher("courtmonitor.local-registry.v1",max)
    return ru.danchenko.courtmonitor.core.EncryptedLocalCaseRegistryStore(
        AndroidPersonalStorage(context,cipher,"local-registry-v1","registry.bin",max),cipher)
}

/** The registry and documents share one process gate for the brief local-only
 * mutations; Activity recreation cannot race a case deletion against document import. */
internal val localRegistryDocumentGate=Any()
private var documentVault:ru.danchenko.courtmonitor.core.LocalDocumentVault?=null

/** Call only on the guarded serial disk worker. The key is deliberately distinct
 * from pairing, snapshots, calendar and registry. Missing key with existing data
 * fails closed instead of generating an unusable replacement key. */
internal fun localDocumentVault(context:Context,registry:ru.danchenko.courtmonitor.core.EncryptedLocalCaseRegistryStore):ru.danchenko.courtmonitor.core.LocalDocumentVault =
    synchronized(localRegistryDocumentGate) {
        documentVault?.let{return@synchronized it}
        val root=File(context.noBackupFilesDir,"local-documents-v1").toPath()
        val noFollow=java.nio.file.LinkOption.NOFOLLOW_LINKS
        if(!java.nio.file.Files.exists(root,noFollow))java.nio.file.Files.createDirectory(root)
        if(!java.nio.file.Files.isDirectory(root,noFollow) || java.nio.file.Files.isSymbolicLink(root))
            throw IOException("private document directory unavailable")
        val alias="courtmonitor.local-documents.v1"
        val keys=KeyStore.getInstance("AndroidKeyStore").apply{load(null)}
        val key=if(keys.containsAlias(alias)) (keys.getKey(alias,null) as? SecretKey
            ?:throw IOException("document key unavailable")) else {
            if(java.nio.file.Files.newDirectoryStream(root).use{it.iterator().hasNext()})
                throw IOException("existing document key unavailable")
            KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore").apply{
                init(KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                    .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setRandomizedEncryptionRequired(true).build())
            }.generateKey()
        }
        ru.danchenko.courtmonitor.core.LocalDocumentVault(root,key,
            caseExists={registry.load()?.find(it)!=null},now={System.currentTimeMillis()/1000})
            .also{documentVault=it}
    }

/** Separate independent background scope and public findings, no pairing key. */
internal fun independentMonitorStore(context:Context):ru.danchenko.courtmonitor.core.EncryptedIndependentMonitorStore {
    val max=ru.danchenko.courtmonitor.core.EncryptedIndependentMonitorStore.MAX_ENCRYPTED_BYTES
    val cipher=AndroidPersonalCipher("courtmonitor.independent-monitor.v1",max)
    return ru.danchenko.courtmonitor.core.EncryptedIndependentMonitorStore(
        AndroidPersonalStorage(context,cipher,"independent-monitor-v1","monitor.bin",max),cipher)
}
