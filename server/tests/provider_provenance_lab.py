"""Synthetic-only provider switch reference; no public route or entitlement mutation.

The source of the assertion is a test fixture, NOT provider authentication.
Never translate a Tochka operation ID into a YooKassa payment ID.
"""
from dataclasses import dataclass
from contextlib import contextmanager
import os

class GateError(ValueError):
    pass


@dataclass(frozen=True)
class Snapshot:
    order: str
    intent: str
    firm: int
    provider: str
    merchant: str
    amount_minor: int
    policy: str
    days: int = 30
    currency: str = "RUB"
    method: str = "sbp"
    channel: str = "pc"
    save_method: bool = False
    test: bool = True


@dataclass(frozen=True)
class Observation:
    order: Snapshot
    payment: str
    state: str
    paid: bool
    final_readback: bool
    operation: str
    receipt: str | None = None
    refund_minor: int = 0


SCHEMA = """
CREATE TABLE lab_intent(intent TEXT PRIMARY KEY,firm INTEGER NOT NULL,
 amount_minor INTEGER NOT NULL,policy TEXT NOT NULL,state TEXT NOT NULL,
 UNIQUE(intent,firm));
CREATE TABLE lab_order(order_id TEXT PRIMARY KEY,intent TEXT NOT NULL,
 firm INTEGER NOT NULL,provider TEXT NOT NULL,merchant TEXT NOT NULL,
 amount_minor INTEGER NOT NULL,policy TEXT NOT NULL, predecessor TEXT UNIQUE,
 state TEXT NOT NULL DEFAULT 'pending', payment TEXT, operation TEXT,
 refund_minor INTEGER NOT NULL DEFAULT 0,
 UNIQUE(provider,merchant,payment), UNIQUE(provider,merchant,operation),
 FOREIGN KEY(intent,firm) REFERENCES lab_intent(intent,firm),
 FOREIGN KEY(predecessor) REFERENCES lab_order(order_id));
CREATE UNIQUE INDEX lab_one_unresolved ON lab_order(firm) WHERE state='pending';
CREATE TABLE lab_receipt(provider TEXT NOT NULL,merchant TEXT NOT NULL,
 receipt TEXT NOT NULL,order_id TEXT NOT NULL UNIQUE,
 PRIMARY KEY(provider,merchant,receipt), FOREIGN KEY(order_id) REFERENCES lab_order(order_id));
CREATE TABLE lab_credit(intent TEXT PRIMARY KEY,order_id TEXT NOT NULL UNIQUE,
 FOREIGN KEY(intent) REFERENCES lab_intent(intent), FOREIGN KEY(order_id) REFERENCES lab_order(order_id));
CREATE TRIGGER lab_order_immutable BEFORE UPDATE OF order_id,intent,firm,provider,merchant,amount_minor,policy,predecessor
 ON lab_order BEGIN SELECT RAISE(ABORT,'immutable order'); END;
CREATE TRIGGER lab_order_no_delete BEFORE DELETE ON lab_order
 BEGIN SELECT RAISE(ABORT,'immutable history'); END;
CREATE TRIGGER lab_order_no_replace BEFORE INSERT ON lab_order
 WHEN EXISTS(SELECT 1 FROM lab_order WHERE order_id=NEW.order_id OR predecessor=NEW.predecessor
  OR (provider=NEW.provider AND merchant=NEW.merchant AND (payment=NEW.payment OR operation=NEW.operation))
  OR (firm=NEW.firm AND state='pending' AND NEW.state='pending'))
 BEGIN SELECT RAISE(ABORT,'immutable history'); END;
"""


class ProviderLab:
    def __init__(self, storage, *, initialize=False):
        self.st = storage
        self._guard()
        if initialize:
            storage.conn.executescript(SCHEMA)

    def _guard(self):
        if (str(self.st.path) != ":memory:" or self.st._existing_identity is not None
            or os.environ.get("COURTMON_LICENSE_MODE") != "development"
            or os.environ.get("PAYMENT_PROVIDER_SWITCH_SYNTHETIC") != "1"):
            raise GateError("isolated synthetic memory only")

    @contextmanager
    def _tx(self):
        self._guard()
        c=self.st.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise

    def _identifier(self, value):
        return isinstance(value,str) and 1 <= len(value) <= 128 and value.isascii() and all(t.isalnum() or t in "-_" for t in value)

    def _validate(self, s):
        if (not isinstance(s, Snapshot) or s.provider not in ("tochka","yookassa")
            or any(not self._identifier(v) for v in (s.order,s.intent,s.merchant,s.policy))
            or type(s.firm) is not int or not self.st.is_personal_firm(s.firm)
            or type(s.amount_minor) is not int or not 1<=s.amount_minor<=100_000_000
            or type(s.days) is not int or s.days!=30 or s.currency!="RUB"
            or s.method!="sbp" or s.channel!="pc" or s.save_method is not False or s.test is not True):
            raise GateError("invalid synthetic manual SBP snapshot")

    def _row(self, c, order_id):
        return c.execute("SELECT * FROM lab_order WHERE order_id=?",(order_id,)).fetchone()

    def _matches(self, r, s):
        return r and tuple(r[k] for k in ("order_id","intent","firm","provider","merchant","amount_minor","policy")) == (
            s.order,s.intent,s.firm,s.provider,s.merchant,s.amount_minor,s.policy)

    def create(self, s, *, confirmed=False, predecessor=None):
        with self._tx() as c:
            self._validate(s)
            if confirmed is not True:
                raise GateError("explicit new checkout required")
            old=self._row(c,s.order)
            if old:
                if not self._matches(old,s) or old["predecessor"]!=predecessor:
                    raise GateError("order already frozen")
                return "same-order" # Never a new payment or a new provider POST
            if (self.st.payment_review_pending(s.firm)
                or c.execute("SELECT 1 FROM payment_orders WHERE firm_id=? AND credited_until IS NULL AND (provider_status IS NULL OR provider_status!='canceled') LIMIT 1",(s.firm,)).fetchone()):
                raise GateError("unresolved canonical order/review")
            if c.execute("SELECT 1 FROM lab_intent WHERE firm=? AND state IN ('open','review') AND intent!=?",(s.firm,s.intent)).fetchone():
                raise GateError("unresolved renewal intent")
            intent=c.execute("SELECT * FROM lab_intent WHERE intent=?",(s.intent,)).fetchone()
            if intent:
                prior=self._row(c,predecessor)
                if (intent["state"]!="open" or (intent["firm"],intent["amount_minor"],intent["policy"])!=(s.firm,s.amount_minor,s.policy)
                    or not prior or prior["intent"]!=s.intent or prior["firm"]!=s.firm
                    or prior["state"]!="canceled" or not prior["payment"] or not prior["operation"]
                    or prior["provider"]==s.provider
                    or c.execute("SELECT 1 FROM lab_order WHERE predecessor=?",(predecessor,)).fetchone()):
                    raise GateError("switch requires original final cancellation plus new confirmed order")
            else:
                if predecessor is not None:
                    raise GateError("unknown predecessor")
                c.execute("INSERT INTO lab_intent VALUES (?,?,?,?,'open')",(s.intent,s.firm,s.amount_minor,s.policy))
            c.execute("INSERT INTO lab_order(order_id,intent,firm,provider,merchant,amount_minor,policy,predecessor) VALUES (?,?,?,?,?,?,?,?)",(
                s.order,s.intent,s.firm,s.provider,s.merchant,s.amount_minor,s.policy,predecessor))
            return "created"

    def observe(self, obs):
        with self._tx() as c:
            if not isinstance(obs,Observation):
                raise GateError("expected fixture")
            s=obs.order; self._validate(s)
            row=self._row(c,s.order)
            if (not self._matches(row,s) or obs.final_readback is not True
                or not self._identifier(obs.payment) or not self._identifier(obs.operation)
                or (s.provider=="yookassa" and obs.operation!=obs.payment)
                or (s.provider=="tochka" and obs.operation==obs.payment)
                or row["payment"] not in (None,obs.payment) or row["operation"] not in (None,obs.operation)
                or type(obs.refund_minor) is not int or not 0<=obs.refund_minor<=s.amount_minor
                or obs.state not in ("pending","canceled","succeeded")
                or (obs.state=="succeeded" and obs.paid is not True)
                or (obs.state!="succeeded" and (obs.paid is not False or obs.receipt is not None or obs.refund_minor!=0))
                or (obs.receipt is not None and not self._identifier(obs.receipt))):
                raise GateError("untrusted/mismatched observation")
            # Bind two provider-specific identifiers; never compare raw IDs across
            # providers. The data model has no common settlement ID proof.
            c.execute("UPDATE lab_order SET payment=?,operation=? WHERE order_id=?",(obs.payment,obs.operation,s.order))
            if row["state"]=="canceled" and obs.state=="succeeded":
                # Real provider contradiction: quarantine, never award time.
                c.execute("UPDATE lab_intent SET state='review' WHERE intent=?",(s.intent,))
                return "review"
            if row["state"] in ("canceled","succeeded") and row["state"]!=obs.state:
                raise GateError("terminal regression")
            if obs.refund_minor<row["refund_minor"]:
                raise GateError("stale refund")
            c.execute("UPDATE lab_order SET state=?,refund_minor=? WHERE order_id=?",(obs.state,obs.refund_minor,s.order))
            if obs.state!="succeeded":
                return obs.state
            if obs.refund_minor:
                c.execute("UPDATE lab_intent SET state='review' WHERE intent=?",(s.intent,))
                return "review"
            if obs.receipt is None:
                return "receipt-unproved"
            old=c.execute("SELECT * FROM lab_receipt WHERE order_id=?",(s.order,)).fetchone()
            if old and (old["provider"],old["merchant"],old["receipt"])!=(s.provider,s.merchant,obs.receipt):
                raise GateError("conflicting receipt")
            if not old:
                c.execute("INSERT INTO lab_receipt VALUES (?,?,?,?)",(s.provider,s.merchant,obs.receipt,s.order))
            intent=c.execute("SELECT * FROM lab_intent WHERE intent=?",(s.intent,)).fetchone()
            if intent["state"]=="review" or self.st.payment_review_pending(s.firm):
                return "review"
            credit=c.execute("SELECT order_id FROM lab_credit WHERE intent=?",(s.intent,)).fetchone()
            if credit:
                if credit[0]!=s.order:
                    c.execute("UPDATE lab_intent SET state='review' WHERE intent=?",(s.intent,))
                    return "review"
                return "same-credit"
            c.execute("INSERT INTO lab_credit VALUES (?,?)",(s.intent,s.order))
            c.execute("UPDATE lab_intent SET state='credited' WHERE intent=?",(s.intent,))
            return "synthetic-credit-marker"
