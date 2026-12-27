"""Closed local accepted-order resolver for a single already approved pilot.

No HTTP, provider call, credential, license mutation or checkout creation.
The protected transport still owns one-order authority and verifies its
manifest/financial evidence independently. A caller must supply the already
reviewed order ID and request digest from trusted composition, not callbacks.
"""
from . import tochka_checkout_quote as Q
from . import tochka_purchase_reservation as R
from . import tochka_provider_contract as P
from .tochka_signal_queue import SignalQueue, QueueError, _id, _clock

def resolve_bound_and_enroll(queue, quotes, order_id, approved_digest, now, *,
                             enabled=False):
    """Atomically reread canonical binding and enroll one existing bound order.

    This does NOT make the earlier operation dispatch/bind transaction atomic
    with enrollment; an interrupted caller can repeat this pass. It never
    starts a payment, changes a quote, or opens a database.
    """
    if (enabled is not True or type(queue) is not SignalQueue
            or type(quotes) is not Q.CheckoutQuotes or queue.conn is not quotes.c):
        raise QueueError("pilot_resolver_disabled")
    order_id,now=_id(order_id),_clock(now)
    if not P._match(approved_digest,P._DIGEST):
        raise QueueError("approved_binding_required")
    c=queue.conn
    queue._begin()
    try:
        quotes._schema()
        reservations=R.PurchaseReservations(c)
        a=c.execute(f"SELECT * FROM {R.AUTH} WHERE order_id=?",(order_id,)).fetchone()
        accepted=c.execute(f"SELECT * FROM {Q.ACCEPT} WHERE order_id=?",(order_id,)).fetchone()
        if a is None or accepted is None or a["request_digest"]!=approved_digest:
            raise QueueError("approved_binding_required")
        q=c.execute(f"SELECT * FROM {Q.QUOTE} WHERE quote_id=?",(a["quote_id"],)).fetchone()
        owner=c.execute("SELECT id,firm_id,email,created_at FROM personal_accounts WHERE id=?",
                        (a["account_id"],)).fetchone()
        offer,fiscal,binding=quotes._offer(a["version"],a["accepted_at"])
        if (q is None or owner is None or
            (q["account_id"],q["firm_id"],q["session_digest"],q["buyer_email_digest"],
             q["offer_digest"],q["version"])!=(a["account_id"],a["firm_id"],a["session_digest"],
             Q._hash(owner["email"]),binding,a["version"]) or
            (accepted["quote_id"],accepted["consent_digest"],accepted["request_digest"],
             accepted["accepted_at"])!=(a["quote_id"],a["consent_digest"],approved_digest,a["accepted_at"])):
            raise QueueError("accepted_binding_required")
        prepared=quotes._prepared(offer,fiscal,owner,order_id,a["consent_digest"])
        bound,o=reservations._bound(prepared)
        attempt=reservations._attempt(order_id)
        link=c.execute(f"SELECT * FROM {R.LINK} WHERE order_id=?",(order_id,)).fetchone()
        if (bound["request_digest"]!=approved_digest or attempt is None or link is None
            or attempt["phase"]!="operation_bound" or
            (attempt["request_digest"],attempt["operation_id"],attempt["finished_at"])!=
            (link["request_digest"],link["operation_id"],link["validated_at"])
            or link["request_digest"]!=approved_digest):
            raise QueueError("bound_operation_required")
        row=c.execute("SELECT state FROM tochka_signal_queue WHERE order_id=?",(order_id,)).fetchone()
        if row is None:
            if (o["provider_payment_id"] is not None or o["provider_status"] is not None
                or o["credited_until"] is not None or o["refunded_amount"]!="0.00"):
                raise QueueError("unsettled_order_required")
            reservations._admit_firm(a)
            c.execute("INSERT INTO tochka_signal_queue VALUES(?,'idle',0,?,0,0,?)",(order_id,now,now))
        c.commit()
        return prepared
    except BaseException:
        c.rollback()
        raise
