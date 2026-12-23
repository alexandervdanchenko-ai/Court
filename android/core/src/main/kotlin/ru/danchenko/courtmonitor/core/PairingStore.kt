package ru.danchenko.courtmonitor.core

import java.time.Instant

/** Шифрование состояния отделено от Android Keystore, чтобы policy и сбои проверялись JVM-тестами. */
interface PairingCipher {
    fun seal(plaintext: ByteArray): ByteArray
    fun open(blob: ByteArray): ByteArray
}

/** Реализация обязана атомарно заменять blob и не сообщать об успехе до синхронизации с диском. */
interface BlobStorage {
    fun read(): ByteArray?
    fun write(blob: ByteArray)
}

/** Отдельное имя сохраняет совместимость pairing API; механизм хранения общий. */
interface PairingBlobStorage : BlobStorage

/**
 * Единственный формат persistent pairing. Повреждённый или нечитаемый blob не удаляется и не заменяется пустым.
 * Синхронизация защищает AtomicFile от конкурентных операций внутри процесса; приложение использует один процесс.
 */
class EncryptedPairingStore(
    private val storage: BlobStorage,
    private val cipher: PairingCipher,
) {
    @Synchronized
    fun load(): PairingState? = readState()

    @Synchronized
    fun loadOrCreate(): PairingState = readState() ?: PairingState.fresh().also(::writeState)

    @Synchronized
    fun savePairing(pair: PairInfo, wifiPairToken: String? = null): PairingState {
        val current = loadOrCreate()
        if (current.isPaired) throw CoreException.badData("замена pairing требует reset с новым узлом")
        val next = current.withPairing(pair, wifiPairToken)
        writeState(next)
        return next
    }

    /**
     * Первичная активация принимает pairing и подписанный доступ одной атомарной записью.
     * Повторное сопряжение здесь запрещено: сначала нужен отдельный безопасный reset канальных состояний.
     */
    @Synchronized
    fun saveActivatedPairing(
        pair: PairInfo,
        wifiPairToken: String?,
        access: VerifiedAccess,
        now: Instant = Instant.now(),
    ): PairingState {
        val current = loadOrCreate()
        if (current.isPaired) throw CoreException.badData("повторная активация без сброса канальных состояний")
        val candidate = current.withPairing(pair, wifiPairToken)
        val verified = SignedDocuments.verifyAccess(
            access.licenseBlob,
            access.roleBlob,
            current.installId,
            now,
        )
        val next = candidate.withAccess(verified)
        writeState(next)
        return next
    }

    /** Лицензия и роль принимаются или отклоняются вместе; старое состояние сохраняется при любой ошибке. */
    @Synchronized
    fun saveAccess(
        access: VerifiedAccess,
        now: Instant = Instant.now(),
        expectedPairing: PairingState? = null,
    ): PairingState {
        val current = loadOrCreate()
        if (expectedPairing != null && !current.samePairing(expectedPairing)) {
            throw CoreException.badData("подключение изменилось во время обновления доступа")
        }
        val verified = SignedDocuments.verifyAccess(
            access.licenseBlob,
            access.roleBlob,
            current.installId,
            now,
        )
        val next = current.withAccess(verified)
        writeState(next)
        return next
    }

    @Synchronized
    fun reset(): PairingState {
        val next = loadOrCreate().reset()
        writeState(next)
        return next
    }

    private fun readState(): PairingState? {
        try {
            val blob = storage.read() ?: return null
            if (blob.isEmpty() || blob.size > MAX_SEALED_BYTES) throw CoreException.badData("размер состояния")
            val plaintext = cipher.open(blob)
            if (plaintext.size > MAX_PLAINTEXT_BYTES) throw CoreException.badData("размер состояния")
            val data = MobileJson.decodeFromString(
                PairingStateData.serializer(),
                String(plaintext, Charsets.UTF_8),
            )
            return PairingState.from(data)
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("защищённое хранилище подключения")
        }
    }

    private fun writeState(state: PairingState) {
        try {
            val plaintext = MobileJson.encodeToString(PairingStateData.serializer(), state.data()).toByteArray()
            if (plaintext.size > MAX_PLAINTEXT_BYTES) throw CoreException.badData("размер состояния")
            val blob = cipher.seal(plaintext)
            if (blob.size > MAX_SEALED_BYTES) throw CoreException.badData("размер состояния")
            storage.write(blob)
        } catch (error: CoreException) {
            throw error
        } catch (_: Exception) {
            throw CoreException.badData("сохранение защищённого подключения")
        }
    }

    companion object {
        const val MAX_PLAINTEXT_BYTES = 64 * 1024
        const val MAX_SEALED_BYTES = MAX_PLAINTEXT_BYTES + 1024
    }
}
