"""Read-only provider GET, atomic local payment observation/reconciliation.

Never creates, captures, refunds or repeats a provider payment.
No payment secrets/identifiers in results returned to a customer.
"""
import os
from datetime import timedelta

from .storage import _utcnow, _iso
from .yookassa import fetch_payment, YooKassaFetchError


def reconcile_known_order(store, order, fetch=None, shop_id=None, secret=None):
    if not order or order["provider"] != "yookassa":
        raise ValueError("Заказ не относится к ЮKassa.")
    from .versioned_tariff import snapshot as tariff_snapshot
    if tariff_snapshot(store.conn,order["order_id"]) is not None:
        raise ValueError("Synthetic versioned order cannot contact payment provider")
    if not order["provider_payment_id"]:
        raise ValueError("Идентификатор платежа ещё не известен; требуется сверка.")
    shop_id = shop_id if shop_id is not None else os.environ.get("YOOKASSA_SHOP_ID", "")
    secret = secret if secret is not None else os.environ.get("YOOKASSA_SECRET_KEY", "")
    if not shop_id or not secret or str(order["shop_id"]) != shop_id:
        raise ValueError("Платёжный сервис для заказа не настроен.")
    payment = (fetch or fetch_payment)(order["provider_payment_id"], shop_id, secret)
    if not isinstance(payment, dict) or payment.get("id") != order["provider_payment_id"]:
        raise ValueError("Идентификатор подтверждённого платежа не совпадает.")
    return store.observe_order_payment(order["order_id"], shop_id, payment)


def reconcile_batch(store, fetch=None, limit=50, now=None):
    """Bound one operator/scheduled pass; old/unknown merchant orders fail closed.
    Unknown provider IDs are enumerated separately, never create new payments.
    """
    now = now or _utcnow()
    limit = max(1, min(int(limit), 200))
    # Reserve a bounded batch before contacting API. Failed attempts also get
    # a cooldown and do not starve other accounts on repeated scheduler runs.
    store.conn.execute("BEGIN IMMEDIATE")
    try:
        cutoff = _iso(now - timedelta(minutes=5))
        rows = store.conn.execute(
            "SELECT * FROM payment_orders WHERE provider='yookassa' AND provider_payment_id IS NOT NULL "
            "AND (provider_status IS NULL OR provider_status!='canceled') "
            "AND (observed_at IS NULL OR observed_at<=?) "
            "AND (reconcile_attempt_at IS NULL OR reconcile_attempt_at<=?) "
            "ORDER BY COALESCE(reconcile_attempt_at,observed_at,created_at),order_id LIMIT ?",
            (cutoff, cutoff, limit)).fetchall()
        store.conn.executemany("UPDATE payment_orders SET reconcile_attempt_at=? WHERE order_id=?",
                               [(_iso(now), row["order_id"]) for row in rows])
        store.conn.commit()
    except BaseException:
        store.conn.rollback()
        raise
    results = []
    for row in rows:
        try:
            order = reconcile_known_order(store, dict(row), fetch)
            results.append({"order_id": row["order_id"], "provider_status": order["provider_status"],
                            "credited": bool(order["credited_until"]), "refunded": order["refunded_amount"]})
        except (YooKassaFetchError, ValueError, TypeError):
            results.append({"order_id": row["order_id"], "error": "requires_reconciliation"})
    unknown = store.conn.execute(
        "SELECT COUNT(*) FROM payment_orders WHERE provider='yookassa' AND provider_payment_id IS NULL "
        "AND created_at<=?", (_iso(now-timedelta(hours=23)),)).fetchone()[0]
    return {"results": results, "unknown_expired": unknown}
