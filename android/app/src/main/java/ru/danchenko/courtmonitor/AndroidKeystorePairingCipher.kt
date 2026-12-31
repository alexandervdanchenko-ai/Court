package ru.danchenko.courtmonitor

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import java.security.GeneralSecurityException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import ru.danchenko.courtmonitor.core.CoreException
import ru.danchenko.courtmonitor.core.PairingCipher

/**
 * Неэкспортируемый AES-256-GCM ключ Android Keystore. Hardware backing не заявляется без KeyInfo/attestation.
 * Аутентификация пользователя не требуется для будущей фоновой синхронизации; ключ недоступен другим приложениям.
 */
class AndroidKeystorePairingCipher(
    private val alias: String = DEFAULT_ALIAS,
) : PairingCipher {
    private val keyStore = KeyStore.getInstance(PROVIDER).apply { load(null) }

    init {
        if (!alias.matches(Regex("[A-Za-z0-9._-]{1,64}"))) throw CoreException.badData("Keystore alias")
    }

    @Synchronized
    private fun key(): SecretKey {
        (keyStore.getKey(alias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, PROVIDER)
        generator.init(
            KeyGenParameterSpec.Builder(
                alias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setKeySize(256)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .setUserAuthenticationRequired(false)
                .build(),
        )
        return generator.generateKey()
    }

    override fun seal(plaintext: ByteArray): ByteArray = try {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        // Android Keystore создаёт случайный IV; повторное использование IV запрещено параметрами ключа.
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val nonce = cipher.iv
        if (nonce.size != NONCE_BYTES) throw GeneralSecurityException("unexpected GCM nonce")
        nonce + cipher.doFinal(plaintext)
    } catch (_: GeneralSecurityException) {
        throw CoreException.badData("шифрование Android Keystore")
    } catch (_: IllegalArgumentException) {
        throw CoreException.badData("шифрование Android Keystore")
    }

    override fun open(blob: ByteArray): ByteArray {
        if (blob.size < NONCE_BYTES + TAG_BYTES) throw CoreException.badData("состояние Android Keystore")
        return try {
            val nonce = blob.copyOfRange(0, NONCE_BYTES)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(TAG_BITS, nonce))
            cipher.doFinal(blob, NONCE_BYTES, blob.size - NONCE_BYTES)
        } catch (_: GeneralSecurityException) {
            throw CoreException.badData("расшифровка Android Keystore")
        } catch (_: IllegalArgumentException) {
            throw CoreException.badData("расшифровка Android Keystore")
        }
    }

    companion object {
        const val DEFAULT_ALIAS = "courtmonitor.pairing.v1"
        private const val PROVIDER = "AndroidKeyStore"
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val NONCE_BYTES = 12
        private const val TAG_BYTES = 16
        private const val TAG_BITS = 128
    }
}
