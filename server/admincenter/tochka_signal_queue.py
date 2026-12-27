"""Disabled-by-default, unmounted durable reconciliation scheduling.

No HTTP handlers, provider traffic, payment/receipt parsing, or ledger writes.
Trusted composition must enroll a previously accepted local order and provide
an independently confirmed settlement adapter; an incoming notification is
only a wake-up for that pre-existing order. No raw callback data retained.
"""
from dataclasses import dataclass
import sqlite3
import re

MAX_ATTEMPTS = 4
LEASE = 60
MAX_CLOCK = 2**40
_SCHEMA = """CREATE TABLE tochka_signal_queue(
 order_id TEXT PRIMARY KEY NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('idle','pending','leased','done','review')),
 attempts INTEGER NOT NULL CHECK(attempts BETWEEN 0 AND 4),
 due INTEGER NOT NULL, lease_until INTEGER NOT NULL,
 generation INTEGER NOT NULL, last_clock INTEGER NOT NULL
)"""
_COLS = ("order_id","state","attempts","due","lease_until","generation","last_clock")

class QueueError(ValueError):
    pass

def _clock(now):
    if type(now) is not int or not 0 <= now <= MAX_CLOCK:
        raise QueueError("invalid_clock")
    return now

def _id(value):
    # CheckoutQuotes.accept creates "order-" + uuid.uuid4().hex.
    if type(value) is str and re.fullmatch(r"order-[0-9a-f]{32}", value, re.ASCII):
        return value
    raise QueueError("invalid_order")

def install_schema(conn, *, enabled=False):
    """Explicit additive migration in caller's transaction; no auto startup."""
    if enabled is not True or not conn.in_transaction:
        raise QueueError("migration_disabled")
    conn.execute(_SCHEMA)

@dataclass(frozen=True)
class Claim:
    order_id: str
    generation: int

class SignalQueue:
    def __init__(self, conn, *, enabled=False):
        if enabled is not True:
            raise QueueError("queue_disabled")
        if tuple(r[1] for r in conn.execute("PRAGMA table_info(tochka_signal_queue)")) != _COLS:
            raise QueueError("queue_schema")
        self.conn = conn

    def _begin(self):
        if self.conn.in_transaction:
            raise QueueError("unexpected_transaction")
        self.conn.execute("BEGIN IMMEDIATE")

    def enroll(self, order_id, now):
        """Trusted operator/composition only. Never callable from notification."""
        order_id, now = _id(order_id), _clock(now)
        self._begin()
        try:
            self.conn.execute("INSERT INTO tochka_signal_queue VALUES(?,'idle',0,?,0,0,?)",
                              (order_id,now,now))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def signal(self, order_id, now):
        """Coalesce a trusted signal. Unknown order is not enrolled automatically."""
        order_id, now = _id(order_id), _clock(now)
        self._begin()
        try:
            row = self.conn.execute("SELECT state,last_clock FROM tochka_signal_queue WHERE order_id=?",
                                    (order_id,)).fetchone()
            if row is None or now < row[1]:
                self.conn.rollback()
                return False
            if row[0] == "idle":
                self.conn.execute("UPDATE tochka_signal_queue SET state='pending',due=?,last_clock=? WHERE order_id=?",
                                  (now, now, order_id))
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

    def claim(self, now):
        now = _clock(now)
        self._begin()
        try:
            # Expired crashed claims consume their bounded attempt as well.
            self.conn.execute("""UPDATE tochka_signal_queue
               SET state='review',lease_until=0,last_clock=?
               WHERE state='leased' AND lease_until<=? AND attempts>=? AND last_clock<=?""",
               (now, now, MAX_ATTEMPTS, now))
            row = self.conn.execute("""SELECT order_id,generation FROM tochka_signal_queue
               WHERE attempts<? AND last_clock<=? AND
                 ((state='pending' AND due<=?) OR (state='leased' AND lease_until<=?))
               ORDER BY due,order_id LIMIT 1""",(MAX_ATTEMPTS,now,now,now)).fetchone()
            if row is None:
                self.conn.commit()
                return None
            self.conn.execute("""UPDATE tochka_signal_queue SET state='leased',attempts=attempts+1,
              generation=generation+1,lease_until=?,last_clock=? WHERE order_id=?""",
              (now+LEASE,now,row[0]))
            self.conn.commit()
            return Claim(row[0], row[1]+1)
        except BaseException:
            self.conn.rollback()
            raise

    def finish(self, claim, outcome, now):
        """Outcome is supplied by the independently confirmed adapter only."""
        now = _clock(now)
        if type(claim) is not Claim or outcome not in ("settled","retry","review"):
            raise QueueError("invalid_completion")
        self._begin()
        try:
            row=self.conn.execute("""SELECT attempts FROM tochka_signal_queue WHERE order_id=?
              AND state='leased' AND generation=? AND lease_until>? AND last_clock<=?""",
              (claim.order_id,claim.generation,now,now)).fetchone()
            if row is None:
                self.conn.rollback()
                return False
            state = "done" if outcome=="settled" else (
                "pending" if outcome=="retry" and row[0]<MAX_ATTEMPTS else "review")
            self.conn.execute("""UPDATE tochka_signal_queue SET state=?,due=?,lease_until=0,last_clock=?
              WHERE order_id=?""",(state,now+min(300,15*2**row[0]),now,claim.order_id))
            self.conn.commit()
            return True
        except BaseException:
            self.conn.rollback()
            raise

def reconcile_bound(checkout, prepared):
    """No adapter construction: supplied typed objects from trusted composition only.

    Existing production checkout independently authenticates financial GET and
    settles idempotently; its receipt_status is intentionally not consulted.
    """
    from .tochka_production_checkout import ProductionCheckout, SettlementResult
    if type(checkout) is not ProductionCheckout:
        raise QueueError("typed_adapter_required")
    result = checkout.reconcile(prepared)
    if type(result) is not SettlementResult or result.state not in ("settled","settled_replay"):
        raise QueueError("expected_settlement")
    return "settled"

def run_bound_once(queue, checkout, resolve_prepared, clock, *, enabled=False):
    """One bounded job, never starts a loop, thread, service or HTTP route.

    resolve_prepared is a trusted internal lookup by the local order ID.
    No callback data is passed to the payment adapter. A crash or expired lease
    leaves the job for bounded replay; credit authority remains in the adapter.
    """
    if enabled is not True or type(queue) is not SignalQueue:
        raise QueueError("worker_disabled")
    from .tochka_production_checkout import ProductionCheckout
    from .tochka_production_transport import LiveTransportError
    if type(checkout) is not ProductionCheckout:
        raise QueueError("typed_adapter_required")
    claim = queue.claim(clock())
    if claim is None:
        return None
    outcome = "review"
    try:
        prepared = resolve_prepared(claim.order_id)
        if prepared.order.order_id != claim.order_id:
            raise QueueError("order_binding")
        outcome = reconcile_bound(checkout, prepared)
    except LiveTransportError as exc:
        # Only known transient read failures retry automatically. A generic
        # financial_confirmation_required may also mean contradictory evidence:
        # keep it for review until the typed adapter distinguishes pending.
        if str(exc) in ("bank_timeout", "bank_request_unconfirmed", "financial_confirmation_pending"):
            outcome = "retry"
    except (QueueError, AttributeError, ValueError, TypeError):
        pass
    return queue.finish(claim, outcome, clock())
