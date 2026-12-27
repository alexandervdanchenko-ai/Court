package ru.danchenko.courtmonitor.core

/** Dormant status presentation only. No account login, QR parsing, transport, grant or storage.
 * The future verified mobile authority must supply the account identity and complete response.
 * A pairing receipt alone (including CONFIRMED_NO_DATA) is not a cabinet response.
 */
internal class CommercialBuyerCabinetPresentation private constructor(private val expectedEmail: String) {
    enum class State { UNAVAILABLE, TRIAL, ACTIVE, COMPLIMENTARY, EXPIRED, REVOKED }
    class Projection(val email: String, val state: String, val checkedAt: Long,
                     val accessUntil: Long, val displayUntil: Long) {
        override fun toString() = "BuyerCabinetProjection(redacted)"
    }
    private var current: Projection? = null
    private var lastTime = -1L
    private var lastCheckedAt = -1L
    var state = State.UNAVAILABLE
        private set
    // Account identifier is available for the owner's screen only while freshly verified.
    val email: String? get() = current?.email
    val accessUntil: Long? get() = current?.accessUntil
    override fun toString() = "CommercialBuyerCabinetPresentation(redacted)"

    private fun clear(next: State) { current = null; state = next }

    fun tick(now: Long, stillCurrentAccount: String?) {
        if (state == State.REVOKED) return
        if (stillCurrentAccount != expectedEmail) { clear(State.REVOKED); return }
        if (now < 0 || now < lastTime) { clear(State.REVOKED); return }
        lastTime = now
        val known = current ?: return
        if (now >= known.displayUntil) clear(State.EXPIRED)
    }
    /** Verified response only; not a successful transport request or a local calculation. */
    fun showVerified(value: Projection, stillCurrentAccount: String?, now: Long) {
        tick(now, stillCurrentAccount)
        if (state == State.REVOKED) return
        val valid = value.email == expectedEmail && value.checkedAt > 0 && value.checkedAt > lastCheckedAt && value.checkedAt <= now &&
            value.accessUntil > now && value.accessUntil - value.checkedAt <= 30L * 86400 && value.displayUntil > now && value.displayUntil <= value.accessUntil &&
            value.displayUntil > value.checkedAt && value.displayUntil - value.checkedAt <= 60 &&
            value.state in setOf("trial", "active", "complimentary") &&
            (value.state != "complimentary" || value.accessUntil - value.checkedAt <= 900)
        if (!valid) { clear(State.UNAVAILABLE); return }
        lastCheckedAt = value.checkedAt
        current = value
        state = when (value.state) {
            "trial" -> State.TRIAL
            "complimentary" -> State.COMPLIMENTARY
            else -> State.ACTIVE
        }
    }
    fun unavailable() { if (state != State.REVOKED) clear(State.UNAVAILABLE) }
    fun revoke() { clear(State.REVOKED) }
    val label: String get() = when (state) {
        State.UNAVAILABLE -> "Доступ не подтвержден"
        State.TRIAL -> "Пробный доступ"
        State.ACTIVE -> "Подписка активна"
        State.COMPLIMENTARY -> "Доступ владельца"
        State.EXPIRED -> "Проверьте состояние доступа"
        State.REVOKED -> "Подключение прекращено"
    }
    companion object {
        // No runtime URL entry or fallback. Production BuildConfig is still disabled/empty;
        // this source-only model has no network code and cannot activate any feature.
        fun available(enabled: Boolean, origin: String): Boolean = enabled && origin == "https://courtmonitor.ru"
        fun start(enabled: Boolean, origin: String, verifiedAccountEmail: String): CommercialBuyerCabinetPresentation {
            require(available(enabled, origin) && verifiedAccountEmail.length in 3..254 &&
                verifiedAccountEmail.count { it == '@' } == 1 && verifiedAccountEmail.none { it.isWhitespace() || it.isISOControl() })
            return CommercialBuyerCabinetPresentation(verifiedAccountEmail)
        }
    }
}
