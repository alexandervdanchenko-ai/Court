"""Closed-default adapter for an already selected local order's callback.

No HTTP endpoint, public key retrieval, provider calls, order discovery,
entitlement mutation, or callback data persistence. Trusted composition must
select the already-enrolled local order, resolve its immutable ExpectedOrder,
and provide the existing pinned verifier's approved JWK. Callback verification
is not financial confirmation: only the reconciliation worker may ask the
independently authenticated adapter to observe and settle the payment.
"""
from .tochka_contract import ExpectedOrder, TochkaNoticeHint, TochkaError, verify_notice_hint, _identity_digest
from .tochka_signal_queue import SignalQueue, QueueError, _id, _clock

def accept_bound_notice(queue, order_id, raw, *, resolve_expected, trusted_jwk, now, enabled=False):
    """Return a local disposition, never an externally mounted acknowledgment."""
    if enabled is not True or type(queue) is not SignalQueue:
        raise QueueError("callback_admission_disabled")
    order_id, now = _id(order_id), _clock(now)
    # This resolver is injected only by trusted composition; the caller
    # cannot submit an ExpectedOrder or choose the verification key via JWT.
    expected = resolve_expected(order_id)
    if type(expected) is not ExpectedOrder or expected.order_id != order_id:
        return "not_bound"
    try:
        hint = verify_notice_hint(raw, trusted_jwk, expected)
    except TochkaError:
        return "not_admitted"
    if type(hint) is not TochkaNoticeHint:
        return "not_admitted"
    expected_digest = _identity_digest(("tochka", expected.customer_code, expected.merchant_id,
        expected.order_id, expected.operation_id, expected.amount_minor, "RUB"))
    if hint.coalescing_key != expected_digest:
        return "not_admitted"
    if hint.decision != "reconcile_required":
        return "review"
    return "signal_committed" if queue.signal(order_id, now) else "not_bound"
