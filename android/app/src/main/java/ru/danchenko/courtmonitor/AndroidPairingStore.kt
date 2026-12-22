package ru.danchenko.courtmonitor

import android.content.Context
import android.util.AtomicFile
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import ru.danchenko.courtmonitor.core.CoreException
import ru.danchenko.courtmonitor.core.EncryptedPairingStore
import ru.danchenko.courtmonitor.core.PairingBlobStorage

/** AtomicFile синхронизирует и атомарно заменяет только зашифрованный blob, никогда не plaintext JSON. */
internal class AtomicFileBlobStorage(
    private val file: AtomicFile,
) : PairingBlobStorage {
    override fun read(): ByteArray? {
        val legacyBackup = File(file.baseFile.path + ".bak")
        if (!file.baseFile.exists() && !legacyBackup.exists()) return null
        file.openRead().use { input ->
            val output = ByteArrayOutputStream()
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                if (output.size() + count > EncryptedPairingStore.MAX_SEALED_BYTES) {
                    throw IOException("pairing state is too large")
                }
                output.write(buffer, 0, count)
            }
            return output.toByteArray()
        }
    }

    override fun write(blob: ByteArray) {
        if (blob.size > EncryptedPairingStore.MAX_SEALED_BYTES) throw IOException("pairing state is too large")
        val parent = file.baseFile.parentFile ?: throw IOException("pairing state has no parent")
        if (!parent.isDirectory && !parent.mkdirs() && !parent.isDirectory) {
            throw IOException("cannot create pairing state directory")
        }
        val stream = file.startWrite()
        try {
            stream.write(blob)
            file.finishWrite(stream)
        } catch (error: Exception) {
            file.failWrite(stream)
            throw error
        }
    }
}

object AndroidPairingStoreFactory {
    /** noBackupFilesDir дополнительно исключает state из Auto Backup; allowBackup=false задан и на уровне приложения. */
    fun create(context: Context): EncryptedPairingStore {
        val appContext = context.applicationContext
        return createAt(
            File(appContext.noBackupFilesDir, "pairing/state-v1.bin"),
            AndroidKeystorePairingCipher.DEFAULT_ALIAS,
        )
    }

    internal fun createAt(file: File, alias: String): EncryptedPairingStore = try {
        EncryptedPairingStore(AtomicFileBlobStorage(AtomicFile(file)), AndroidKeystorePairingCipher(alias))
    } catch (error: CoreException) {
        throw error
    } catch (_: Exception) {
        throw CoreException.badData("инициализация Android Keystore")
    }
}
