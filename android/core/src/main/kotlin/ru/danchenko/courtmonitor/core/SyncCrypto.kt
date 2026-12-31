package ru.danchenko.courtmonitor.core

import java.io.ByteArrayOutputStream
import java.security.GeneralSecurityException
import java.security.SecureRandom
import java.util.Base64
import java.util.UUID
import java.util.zip.DataFormatException
import java.util.zip.Inflater
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject

/** 256-битный ключ фирмы. Не является data class, чтобы случайный toString не раскрыл ключ. */
class SyncKey(rawKey: ByteArray) {
    private val bytes: ByteArray

    init {
        if (rawKey.size != KEY_BYTES) throw CoreException.badKey()
        bytes = rawKey.copyOf()
    }

    val raw: ByteArray
        get() = bytes.copyOf()

    /** AES-GCM combined: 12 байт nonce + ciphertext + 16 байт tag, без AAD. */
    fun open(blob: ByteArray): ByteArray {
        if (blob.size < NONCE_BYTES + TAG_BYTES) throw CoreException.badData("неверный ключ или повреждённый файл")
        return try {
            val nonce = blob.copyOfRange(0, NONCE_BYTES)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, SecretKeySpec(bytes, "AES"), GCMParameterSpec(TAG_BITS, nonce))
            cipher.doFinal(blob, NONCE_BYTES, blob.size - NONCE_BYTES)
        } catch (_: GeneralSecurityException) {
            throw CoreException.badData("неверный ключ или повреждённый файл")
        } catch (_: IllegalArgumentException) {
            throw CoreException.badData("неверный ключ или повреждённый файл")
        }
    }

    fun seal(plaintext: ByteArray): ByteArray {
        return try {
            val nonce = ByteArray(NONCE_BYTES).also(SecureRandom()::nextBytes)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, SecretKeySpec(bytes, "AES"), GCMParameterSpec(TAG_BITS, nonce))
            nonce + cipher.doFinal(plaintext)
        } catch (_: GeneralSecurityException) {
            throw CoreException.badData("шифрование")
        }
    }

    fun readJournalLine(line: String): JsonObject = try {
        val sealed = Base64.getDecoder().decode(line.trim())
        MobileJson.parseToJsonElement(String(open(sealed), Charsets.UTF_8)).jsonObject
    } catch (_: CoreException) {
        throw CoreException.badData("строка журнала")
    } catch (_: Exception) {
        throw CoreException.badData("строка журнала")
    }

    fun journalLine(entry: JsonObject): String =
        Base64.getEncoder().encodeToString(seal(MobileJson.encodeToString(JsonObject.serializer(), entry).toByteArray()))

    companion object {
        const val KEY_BYTES = 32
        private const val NONCE_BYTES = 12
        private const val TAG_BYTES = 16
        private const val TAG_BITS = 128

        fun fromBase64Url(encoded: String): SyncKey {
            if (!encoded.matches(Regex("[A-Za-z0-9_-]{43}"))) throw CoreException.badKey()
            return try {
                SyncKey(Base64.getUrlDecoder().decode(encoded))
            } catch (_: IllegalArgumentException) {
                throw CoreException.badKey()
            }
        }
    }
}

object StrictBase64 {
    /** Канонический RFC 4648 base64 для relay; whitespace и лишний padding запрещены. */
    fun decode(text: String, maxBytes: Int): ByteArray {
        val maxCharacters = ((maxBytes.toLong() + 2L) / 3L) * 4L + 4L
        if (maxBytes < 0 || text.isEmpty() || text.length % 4 != 0 || text.length.toLong() > maxCharacters) {
            throw CoreException.badData("base64")
        }
        val valid = text.all { char ->
            char in 'A'..'Z' || char in 'a'..'z' || char in '0'..'9' || char == '+' || char == '/' || char == '='
        }
        if (!valid) throw CoreException.badData("base64")
        return try {
            val bytes = Base64.getDecoder().decode(text)
            if (bytes.size > maxBytes || Base64.getEncoder().encodeToString(bytes) != text) {
                throw CoreException.badData("base64")
            }
            bytes
        } catch (_: IllegalArgumentException) {
            throw CoreException.badData("base64")
        }
    }
}

object MobileCrypto {
    const val MAX_SNAPSHOT_BYTES = 64 * 1024 * 1024
    const val MAX_PLAINTEXT_BYTES = 64 * 1024 * 1024

    fun decodeSnapshot(blob: ByteArray, key: SyncKey): MobileSnapshot {
        if (blob.isEmpty() || blob.size > MAX_SNAPSHOT_BYTES) throw CoreException.badData("размер снимка")
        val compressed = key.open(blob)
        if (compressed.size > MAX_SNAPSHOT_BYTES) throw CoreException.badData("размер сжатого снимка")
        val plaintext = inflateRaw(compressed, MAX_PLAINTEXT_BYTES)
        return try {
            MobileJson.decodeFromString(MobileSnapshot.serializer(), String(plaintext, Charsets.UTF_8))
        } catch (_: Exception) {
            throw CoreException.badData("формат снимка")
        }
    }

    /** Raw DEFLATE без zlib-заголовка, с явным пределом распаковки и отклонением усечённого потока. */
    fun inflateRaw(data: ByteArray, maxBytes: Int): ByteArray {
        if (data.isEmpty() || maxBytes < 0) throw CoreException.badData("сжатие")
        val inflater = Inflater(true)
        val output = ByteArrayOutputStream(minOf(data.size.toLong() * 2L, maxBytes.toLong()).toInt())
        try {
            inflater.setInput(data)
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
            while (!inflater.finished()) {
                val count = inflater.inflate(buffer)
                if (count > 0) {
                    if (output.size().toLong() + count > maxBytes) throw CoreException.badData("предел распаковки")
                    output.write(buffer, 0, count)
                } else if (inflater.needsDictionary() || inflater.needsInput()) {
                    throw CoreException.badData("неполное сжатие")
                } else {
                    throw CoreException.badData("сжатие не продвигается")
                }
            }
            if (inflater.remaining != 0) throw CoreException.badData("лишние данные после сжатия")
            return output.toByteArray()
        } catch (error: CoreException) {
            throw error
        } catch (_: DataFormatException) {
            throw CoreException.badData("сжатие")
        } finally {
            inflater.end()
        }
    }
}

fun newGid(): String = UUID.randomUUID().toString().replace("-", "").lowercase()
