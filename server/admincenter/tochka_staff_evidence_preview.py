"""Read-only, route-independent presentation of the synthetic durable journal.

This module is not staff authentication, a production receipt verifier or a
payment authority. An existing synthetic buyer session only restricts the
fixture order being inspected. No raw identifiers or provider data leave it.
"""
from decimal import Decimal, InvalidOperation
from .tochka_durable_provider_bridge import DurableProviderBridge
from .tochka_provider_contract import AttemptPhase
from .tochka_settlement_lab import _id

LABELS={
    "reserved":"Учебный заказ: отправка не подтверждена",
    "possibly_sent":"Учебный заказ: неопределённый ответ — требуется проверка",
    "needs_review":"Учебный заказ: требуется сверка",
    "pending":"Учебный заказ: ожидает подтверждения",
    "awaiting_fiscal":"Учебная оплата подтверждена — реальный чек не подтверждён",
    "synthetic_credited":"Учебное зачисление совпало с журналом",
    "review":"Учебный заказ: требуется сверка",
    "refunded":"Учебный возврат: требуется сверка",
    "canceled":"Учебный заказ: отменён",
    "expired":"Учебный заказ: истёк",
}

def _view(state, *, credited=False):
    return {"synthetic":True,"payment_state":state,"payment_label":LABELS[state],
            "receipt_state":"synthetic_match" if credited else "unverified",
            "receipt_label":("Совпадение учебного чека; реальный чек не подтверждён"
                             if credited else "Реальный чек не подтверждён"),
            "actual_receipt_verified":False,"live_revenue_minor":0,"license_issued":False}

def _projection(lab, token, oid):
    m,o,v=lab._bound(token,oid)
    attempt=lab._attempt(oid)
    payment=m["payment_id"]
    ledger=lab.c.execute("SELECT firm_id,amount,period_days,new_paid_until FROM payments "
                         "WHERE provider='tochka' AND ext_id=?",(payment,)).fetchone() if payment else None
    hold=lab.c.execute("SELECT 1 FROM payment_review_holds WHERE order_id=? AND resolved_at IS NULL",(oid,)).fetchone()
    try:
        refunded=Decimal(o["refunded_amount"])
        if not refunded.is_finite() or refunded<0 or refunded>Decimal(o["amount"]):
            return _view("review")
    except (InvalidOperation,TypeError,ValueError):
        return _view("review")
    if refunded>0:
        return _view("refunded")
    if hold or o["provider_status"]=="review":
        return _view("review")
    if not attempt or attempt.phase is AttemptPhase.RESERVED:
        if any((m["operation_id"],m["payment_id"],m["approval_id"],m["receipt_id"],
                o["provider_payment_id"],o["credited_until"],o["observed_at"],ledger,
                o["provider_status"] not in (None,"expired"))):
            return _view("review")
        return _view("expired" if o["provider_status"]=="expired" else "reserved")
    if attempt.phase in (AttemptPhase.DISPATCH_STARTED,AttemptPhase.REVIEW):
        if any((m["operation_id"],m["payment_id"],m["approval_id"],m["receipt_id"],
                o["provider_payment_id"],o["credited_until"],o["observed_at"],ledger,o["provider_status"])):
            return _view("review")
        return _view("possibly_sent" if attempt.phase is AttemptPhase.DISPATCH_STARTED else "needs_review")
    if (attempt.phase is not AttemptPhase.OPERATION_BOUND or not m["operation_id"]
            or attempt.operation_id!=m["operation_id"] or payment!=o["provider_payment_id"]
            or not _id(m["operation_id"])
            or any(value is not None and not _id(value) for value in (payment,m["approval_id"],m["receipt_id"]))):
        return _view("review")
    if o["credited_until"] or ledger or m["receipt_id"]:
        if (o["provider_status"]=="approved" and payment and m["approval_id"] and m["receipt_id"]
                and o["observed_at"] and o["credited_until"] and ledger
                and tuple(ledger)==(m["firm_id"],o["amount"],o["period_days"],o["credited_until"])):
            return _view("synthetic_credited",credited=True)
        return _view("review")
    status=o["provider_status"]
    if status=="approved":
        return _view("awaiting_fiscal" if payment and m["approval_id"] and o["observed_at"] else "review")
    if status is None:
        return _view("pending" if not any((payment,m["approval_id"],o["observed_at"])) else "review")
    if status in ("pending","canceled"):
        return _view(status if payment and m["approval_id"] and o["observed_at"] else "review")
    return _view("review")

def project_synthetic_order(lab, token, oid, *, synthetic=False):
    """Fixed labels from one query-only snapshot of a pinned fictional order."""
    if synthetic is not True or type(lab) is not DurableProviderBridge:
        raise ValueError("Synthetic preview only")
    lab._guard()
    c=lab.c
    if c.in_transaction:
        raise ValueError("Independent read snapshot required")
    old=c.execute("PRAGMA query_only").fetchone()[0]
    c.execute("PRAGMA query_only=ON")
    try:
        c.execute("BEGIN")
        return _projection(lab,token,oid)
    finally:
        if c.in_transaction:
            c.rollback()
        if not old:
            c.execute("PRAGMA query_only=OFF")
