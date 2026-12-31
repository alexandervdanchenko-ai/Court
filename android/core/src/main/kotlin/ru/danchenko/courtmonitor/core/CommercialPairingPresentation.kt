package ru.danchenko.courtmonitor.core

/**
 * Dormant presentation boundary for the reviewed endpoint ceremony (CMPO1/CMPR1).
 * Not a QR parser, verifier, key store, grant, or data admission. Only a future
 * independently verified authority can supply these metadata values. The UI
 * must never construct them from QR/relay bytes or its own calculated consent.
 * No keys, tokens or wire bytes are retained. Nothing is enabled by this class.
 */
internal class CommercialPairingPresentation(private val expected: Scope) {
    data class Scope(val account: String, val pc: String, val phone: String)
    data class Transcript(
        val scope: Scope, val pair: String, val generation: String,
        val fingerprint: String, val issued: Long, val expires: Long, val grantExpires: Long
    )
    // From future independent signature, transcript, both-consents and final ack
    // verifier only; a transport success or old status grant is not a receipt.
    data class VerifiedReceipt(val transcript: Transcript, val observed: Long, val expires: Long)
    enum class View { EMPTY, WAITING_COMPARISON, LOCAL_CONFIRMED, CONFIRMED_NO_DATA, EXPIRED, REVOKED, UNCERTAIN }
    var view = View.EMPTY
        private set
    private var candidate: Transcript? = null
    private var consentAt: Long? = null
    private var receipt: VerifiedReceipt? = null
    private var lastTime = -1L
    val fingerprintForComparison: String?
        get() = candidate?.fingerprint?.takeIf { view == View.WAITING_COMPARISON }
    private fun hex(value: String, size: Int) = value.length == size && value.all { it in '0'..'9' || it in 'a'..'f' }
    private fun canonical(t: Transcript) =
        t.scope == expected && listOf(expected.account, expected.pc, expected.phone).all { hex(it, 64) } &&
            expected.pc != expected.phone && hex(t.pair,32) && hex(t.generation,32) && t.pair != t.generation &&
            hex(t.fingerprint,64) && t.issued > 0 && t.expires > t.issued &&
            t.expires - t.issued <= 300 && t.grantExpires >= t.expires &&
            t.grantExpires - t.issued <= 900

    private fun clear(next: View) {
        candidate = null; consentAt = null; receipt = null; view = next
    }
    fun tick(now: Long, current: Scope?) {
        if (view == View.REVOKED || view == View.EXPIRED || view == View.UNCERTAIN) return
        if (current != expected) { clear(View.REVOKED); return }
        if (now < 0 || now < lastTime) { clear(View.UNCERTAIN); return }
        lastTime = now
        val end = receipt?.expires ?: candidate?.expires ?: return
        if (now >= end) clear(View.EXPIRED)
    }
    /** Both signed endpoint contributions already checked by the future verifier. */
    fun displayVerifiedTranscript(t: Transcript, current: Scope?, now: Long) {
        tick(now,current)
        require(view == View.EMPTY && canonical(t) && now in t.issued until t.expires)
        candidate = t; view = View.WAITING_COMPARISON
    }
    /** The independent peer's full display is compared by the user, not auto-confirmed. */
    fun confirmComparison(comparedFingerprint: String, explicitlyConfirmed: Boolean, current: Scope?, now: Long) {
        tick(now,current)
        require(view == View.WAITING_COMPARISON && explicitlyConfirmed &&
            candidate?.fingerprint == comparedFingerprint)
        consentAt = now; view = View.LOCAL_CONFIRMED
    }
    /** Presentation only; separate live authority is still required for all data. */
    fun presentVerifiedReceipt(value: VerifiedReceipt, current: Scope?, now: Long) {
        tick(now,current)
        val t = candidate
        val consent = consentAt
        require(view == View.LOCAL_CONFIRMED && t != null && consent != null &&
            value.transcript == t && value.observed in consent..now &&
            value.observed < t.expires && now < value.expires && value.expires <= t.grantExpires)
        receipt = value; view = View.CONFIRMED_NO_DATA
    }
    fun revoke() { clear(View.REVOKED) }
    // A restart creates EMPTY; no restore API, no inferred consent, no offline
    // grant. Durable one-use/tombstone state belongs to the reviewed authority,
    // not this screen model. Lost acknowledgement cannot imply success.
    val label: String get() = when (view) {
        View.EMPTY -> "Подключение не подтверждено"
        View.WAITING_COMPARISON -> "Сверьте полные отпечатки на телефоне и ПК"
        View.LOCAL_CONFIRMED -> "Ожидается подтверждение подключения"
        View.CONFIRMED_NO_DATA -> "Подключение подтверждено. Данные ещё не получены"
        View.EXPIRED -> "Срок подключения истёк"
        View.REVOKED -> "Подключение отозвано"
        View.UNCERTAIN -> "Подключение не подтверждено. Повторите проверку"
    }
}
