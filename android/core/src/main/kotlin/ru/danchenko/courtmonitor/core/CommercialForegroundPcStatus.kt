package ru.danchenko.courtmonitor.core

import java.util.UUID

/**
 * DORMANT PURE REDUCER: foreground presentation of an already authenticated PC status
 * observation, not a wire parser, certificate checker, transport, or button. No call sites are enabled.
 * Ref 3c5db5e: delivery expiry can be advanced by status inquiry even when
 * the PC is offline. WorkManager may be delayed; foreground observation is
 * independent of background scheduling. No command execution or retry here.
 */
internal class CommercialForegroundPcStatus(
    private val scope: Scope, private val grantExpiry: Long,
    private val maxObservationAge: Long
) {
    // Caller supplies the reviewed presentation freshness window; no product default.
    init { require(maxObservationAge > 0) }
    enum class Remote { WAITING, CONFIRMATION_REQUIRED, RUNNING, COMPLETE, DECLINED, EXPIRED, REVOKED, RATE_LIMITED, FAILED }
    enum class View { NONE, WAITING, CONFIRMATION_REQUIRED, RUNNING, COMPLETE, DECLINED, EXPIRED, REVOKED, RATE_LIMITED, FAILED, UNCERTAIN }
    data class Scope(val account: String, val phone: String, val pc: String, val pair: String, val generation: String)
    // This value is not a verifier. A separate trusted adapter must verify
    // authentic account/device/pair authority and status provenance first.
    // Never construct it from raw transport JSON in UI code.
    data class VerifiedSnapshot(val scope: Scope, val command: String, val observed: Long, val state: Remote)
    companion object {
        /**
         * Domain consistency only for a reply already authenticated by the
         * separate future authority adapter. This is not a wire verifier.
         * The adapter must independently confirm its live grant before calling.
         */
        internal fun eligibleNewObservation(
            value: VerifiedSnapshot, expected: Scope, current: Scope, command: String,
            issued: Long, deadline: Long, grantExpiry: Long, maxAge: Long,
            lastObserved: Long, now: Long
        ): Boolean {
            val canonicalScope = listOf(expected.account, expected.phone, expected.pc)
                .all { it.matches(Regex("[0-9a-f]{64}")) } &&
                listOf(expected.pair, expected.generation).all { it.matches(Regex("[0-9a-f]{32}")) }
            if (!canonicalScope || expected != current || value.scope != expected || value.command != command) return false
            val canonicalCommand = try { UUID.fromString(command).toString() == command }
                catch (_: IllegalArgumentException) { false }
            if (!canonicalCommand || issued < 0 || issued >= deadline || deadline > grantExpiry ||
                maxAge <= 0 || now >= grantExpiry || value.observed !in issued..now ||
                value.observed <= lastObserved || now - value.observed > maxAge) return false
            return when (value.state) {
                Remote.WAITING, Remote.CONFIRMATION_REQUIRED -> value.observed < deadline
                Remote.EXPIRED -> value.observed >= deadline
                else -> true
            }
        }
    }

    var view = View.NONE
        private set
    private var command: String? = null
    private var issued = -1L
    private var deadline = -1L
    private var accepted: VerifiedSnapshot? = null

    /** One explicit foreground intent; action is fixed check_cases_on_pc. */
    fun begin(id: String, now: Long, expires: Long) {
        require(view == View.NONE && now >= 0 && now < expires &&
                expires <= grantExpiry && expires - now <= 900 &&
                UUID.fromString(id).toString() == id)
        command = id; issued = now; deadline = expires; view = View.WAITING
    }

    /** Local time/transport loss never claims the remote terminal state. */
    fun tick(now: Long) {
        if (now >= grantExpiry) { revoke(); return }
        if (now >= deadline && view in setOf(View.WAITING, View.CONFIRMATION_REQUIRED))
            view = View.UNCERTAIN
        val last = accepted
        // A nonterminal observation is no longer current without a fresh reply.
        // Treat clock regression as uncertain, and do not invent a terminal outcome.
        if (last != null && view in setOf(View.WAITING, View.CONFIRMATION_REQUIRED, View.RUNNING) &&
            (now < last.observed || now - last.observed > maxObservationAge))
            view = View.UNCERTAIN
    }
    fun transportLost() {
        if (view in setOf(View.WAITING, View.CONFIRMATION_REQUIRED, View.RUNNING))
            view = View.UNCERTAIN
    }
    fun revoke() { accepted = null; view = View.REVOKED }

    /** Apply exact authenticated current-status snapshot, not transport OK. */
    fun accept(value: VerifiedSnapshot, current: Scope, now: Long) {
        require(current == scope && now < grantExpiry && view != View.REVOKED)
        require(value.scope == scope && value.command == command && command != null &&
                value.observed in issued..now)
        val old = accepted
        if (old == value) { tick(now); return } // stale repeat never clears uncertainty
        // Age the current presentation even if the new observation is rejected.
        tick(now)
        require(view != View.REVOKED && eligibleNewObservation(value, scope, current, command!!,
            issued, deadline, grantExpiry, maxObservationAge, old?.observed ?: -1L, now))
        // Polling may skip intermediate states; a COMPLETE snapshot is safe
        // only at the separately verified status boundary, not a local event.
        val next = value.state
        val valid = when (old?.state) {
            null, Remote.WAITING -> true
            Remote.CONFIRMATION_REQUIRED -> next != Remote.WAITING
            Remote.RUNNING -> next in setOf(Remote.RUNNING,Remote.COMPLETE,Remote.REVOKED,Remote.FAILED)
            else -> next == old.state // terminal observation cannot regress
        }
        require(valid)
        // Delivery deadline and observation age were checked above. A running
        // check can outlive delivery expiry while fresh status remains available.
        accepted = value
        view = View.valueOf(next.name)
        tick(now)
    }

    // Pure presentation labels. No UI/transport entry point uses this reducer.
    val label: String get() = when (view) {
        View.NONE -> "Проверить дела на компьютере"
        View.WAITING -> "Запрос ожидает ответа ПК"
        View.CONFIRMATION_REQUIRED -> "Требуется подтверждение на ПК"
        View.RUNNING -> "Проверка выполняется на ПК"
        View.COMPLETE -> "Получено подтверждение завершения на ПК"
        View.DECLINED -> "Запрос отклонён"
        View.EXPIRED -> "ПК не подтвердил запрос до истечения срока"
        View.REVOKED -> "Подключение больше недействительно"
        View.RATE_LIMITED -> "Повторная проверка ограничена"
        View.FAILED -> "ПК сообщил об ошибке"
        View.UNCERTAIN -> "Нет актуального ответа ПК; результат не подтверждён"
    }
}
