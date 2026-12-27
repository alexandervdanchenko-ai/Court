"""Closed fallback for lost callback, after the established LOCAL link expiry.

This is not a bank expiry interpretation or payment operation. It places only
existing accepted, operation-bound, unsettled orders in the signal queue.
No provider call, callback route, entitlement action, retry loop or payment
creation. A late actual payment can still be reconciled via the existing
independent financial adapter; a review hold is never an entitlement denial.
"""
from . import tochka_purchase_reservation as R
from .tochka_signal_queue import SignalQueue, QueueError, _clock, _id

MAX_BATCH = 20

def admit_expired_bound_orders(queue, reservations, now, *, limit=MAX_BATCH, enabled=False):
    """One bounded batch on the same canonical SQLite connection as queue.

    Caller must supply the already explicitly migrated, admitted reservation
    and scheduling objects. No database connection is opened here.
    """
    if (enabled is not True or type(queue) is not SignalQueue
            or type(reservations) is not R.PurchaseReservations
            or queue.conn is not reservations.c):
        raise QueueError("fallback_disabled")
    if type(limit) is not int or not 1 <= limit <= MAX_BATCH:
        raise QueueError("invalid_batch")
    now = _clock(now)
    c = queue.conn
    queue._begin()
    try:
        R._basic_connection(c)
        R._assert_schema(c,R._SCHEMA)
        # A local expiry only schedules review/confirmation. It does not
        # expire bank funds or forbid later authenticated evidence.
        rows = c.execute(f"""SELECT a.order_id, q.state
          FROM {R.AUTH} a JOIN {R.ATTEMPT} t ON t.order_id=a.order_id
          JOIN {R.LINK} l ON l.order_id=a.order_id
          JOIN payment_orders o ON o.order_id=a.order_id
          JOIN valid_versioned_order_tariffs v ON v.order_id=a.order_id
          LEFT JOIN tochka_signal_queue q ON q.order_id=a.order_id
          WHERE t.phase='operation_bound' AND t.operation_id=l.operation_id
            AND a.request_digest=t.request_digest AND a.request_digest=l.request_digest
            AND t.finished_at=l.validated_at AND l.expires_at<=?
            AND o.provider='tochka' AND o.shop_id=a.merchant_id AND o.firm_id=a.firm_id
            AND o.provider_payment_id IS NULL AND o.provider_status IS NULL
            AND o.credited_until IS NULL AND o.refunded_amount='0.00'
            AND v.version=a.version AND v.amount_minor=a.amount_minor
            AND v.policy_id=a.policy_id AND v.consent_digest=a.consent_digest
            AND v.accepted_at=strftime('%Y-%m-%d %H:%M:%S',a.accepted_at,'unixepoch')
            AND (q.order_id IS NULL OR (q.state='idle' AND q.last_clock<=?))
          ORDER BY l.expires_at,a.order_id LIMIT ?""",(now,now,limit)).fetchall()
        count=0
        for row in rows:
            order_id = _id(row[0])
            if row[1] is None:
                c.execute("INSERT INTO tochka_signal_queue VALUES(?,'pending',0,?,0,0,?)",
                          (order_id,now,now))
            else:
                changed=c.execute("""UPDATE tochka_signal_queue SET state='pending',due=?,last_clock=?
                    WHERE order_id=? AND state='idle' AND last_clock<=?""",
                    (now, now, order_id, now)).rowcount
                if changed != 1:
                    raise QueueError("fallback_state_changed")
            count+=1
        c.commit()
        return count
    except BaseException:
        c.rollback()
        raise
