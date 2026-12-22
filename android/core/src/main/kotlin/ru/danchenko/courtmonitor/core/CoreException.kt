package ru.danchenko.courtmonitor.core

/** Безопасная ошибка ядра: не содержит ключей, QR, ciphertext или содержимого дел. */
class CoreException private constructor(message: String) : Exception(message) {
    companion object {
        fun badKey(): CoreException = CoreException(
            "Код подключения не распознан. Используйте QR из настроек совместной работы на компьютере.",
        )

        fun badData(detail: String): CoreException = CoreException("Данные не прочитаны: $detail")
    }
}
