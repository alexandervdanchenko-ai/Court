"""Synthetic-only durable bridge from the pure provider contract to the lab.

No HTTP, credentials, production mode, routes, or actual bank provider.
The fake registry commits independently after the local dispatch reservation.
Its presence/absence is NEVER used to grant another dispatch.
"""
from datetime import datetime, timezone
import json
import sqlite3
import uuid

from .tochka_durable_settlement import DurableSettlement, CUSTOMER, SHOP
from .tochka_provider_contract import (
    AttemptPhase, CreateAttempt, CreateOutcome, PreparedCreate, ProviderContractError,
    reserve_attempt, mark_dispatch_started, classify_create_outcome,
)

# Fixed fictional wire-shaped counterparts of the intentionally non-wire lab
# identifiers. No configurable merchant, URL or provider.
FIXTURE_CUSTOMER = "1234567ab"
FIXTURE_MERCHANT = "200000000001099"
FIXTURE_ORIGIN = "https://pay.example.invalid"
SCHEMA = """
CREATE TABLE durable_create_attempt(
 order_id TEXT PRIMARY KEY REFERENCES durable_order_map(order_id),
 request_digest TEXT NOT NULL CHECK(length(request_digest)=64),
 phase TEXT NOT NULL CHECK(phase IN ('reserved','possibly_sent','operation_bound','needs_review')),
 operation_id TEXT UNIQUE,
 CHECK((phase='operation_bound' AND operation_id IS NOT NULL)
       OR (phase!='operation_bound' AND operation_id IS NULL)));
"""


class DurableProviderBridge(DurableSettlement):
    @classmethod
    def create(cls, clock):
        lab = DurableSettlement.create(clock)
        try:
            with lab._tx():
                lab.c.execute(SCHEMA)
            handle = lab.handle
        finally:
            lab.close()
        return cls(handle, clock)

    def __init__(self, handle, clock):
        super().__init__(handle, clock)
        try:
            self._guard()
            if not self.c.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                  "AND name='durable_create_attempt'").fetchone():
                raise ValueError("Bridge fixture required")
        except BaseException:
            self.close()
            raise

    def _prepared_binding(self, token, oid, prepared):
        m, o, v = self._bound(token, oid)
        owner = self._owner(token)
        if type(prepared) is not PreparedCreate:
            raise ProviderContractError("invalid_prepared_order")
        p = prepared.order
        if ((m["customer"], m["merchant"]) != (CUSTOMER, SHOP)
                or (p.customer_code, p.merchant_id, p.order_id, p.amount_minor,
                    p.policy_id, p.consent_digest, p.period_days, p.receipt_email) !=
                    (FIXTURE_CUSTOMER, FIXTURE_MERCHANT, oid, v["amount_minor"],
                     v["policy_id"], m["consent_digest"], o["period_days"], owner["email"])
                or prepared.policy.payment_link_origins != (FIXTURE_ORIGIN,)
                or p.ttl_minutes * 60 != m["expires_at"] - m["created_at"]):
            raise ProviderContractError("canonical_prepared_order_mismatch")
        return m, o, v

    def _attempt(self, oid):
        row = self.c.execute("SELECT * FROM durable_create_attempt WHERE order_id=?", (oid,)).fetchone()
        if row is None:
            return None
        return CreateAttempt(row["order_id"], row["request_digest"], AttemptPhase(row["phase"]),
                             row["operation_id"] or "")

    def _require_new_dispatch(self, m, o):
        if (m["operation_id"] or o["provider_status"] is not None
                or self.ac.now() >= m["expires_at"]):
            raise ValueError("Expired or already bound order")
        self.st.require_trial_payment_available(
            m["firm_id"], datetime.fromtimestamp(self.ac.now(), timezone.utc).replace(tzinfo=None))

    def reserve(self, token, oid, prepared):
        with self._tx():
            m, o, _ = self._prepared_binding(token, oid, prepared)
            expected = reserve_attempt(prepared)
            prior = self._attempt(oid)
            if prior is not None:
                if prior.request_digest != expected.request_digest:
                    raise ProviderContractError("attempt_order_mismatch")
                return prior
            self._require_new_dispatch(m, o)
            self.c.execute("INSERT INTO durable_create_attempt VALUES(?,?,?,NULL)",
                           (oid, expected.request_digest, expected.phase.value))
            return expected

    def _fake_create(self, token, oid, prepared, outcome):
        """One synthetic independent commit, with deliberately uncertain replies."""
        with self._tx():
            m, o, v = self._prepared_binding(token, oid, prepared)
            prior = self._attempt(oid)
            if prior is None or prior.phase is not AttemptPhase.DISPATCH_STARTED or prior.request_digest != prepared.request_digest:
                raise ValueError("No durable dispatch marker")
            self._require_new_dispatch(m, o)
            # INSERT only, never lookup/reuse or retry as a create.
            op = "synthetic-operation-" + uuid.uuid4().hex
            self.c.execute("INSERT INTO durable_mock_create VALUES(?,?,?,?,?)",
                           (oid, op, CUSTOMER, SHOP, v["amount_minor"]))
        if outcome == "timeout":
            raise TimeoutError("Synthetic lost create response")
        if outcome == "http-error":
            return 503, None
        if outcome == "malformed":
            return 200, b"{}"
        row = prepared.body()["Data"]
        row.pop("saveCard")
        row.update(status="CREATED", operationId=op,
                   paymentLink=FIXTURE_ORIGIN + "/order/" + op)
        return 200, json.dumps({"Data": row}, ensure_ascii=False).encode("utf-8")

    def dispatch(self, token, oid, prepared, *, outcome="created", fault=None):
        """Fixed fake only. A committed dispatch marker is never a retry token."""
        if outcome not in ("created", "timeout", "http-error", "malformed"):
            raise ValueError("Unknown fixture outcome")
        self.reserve(token, oid, prepared)
        with self._tx():
            m, o, _ = self._prepared_binding(token, oid, prepared)
            prior = self._attempt(oid)
            if prior.request_digest != prepared.request_digest:
                raise ProviderContractError("attempt_order_mismatch")
            if prior.phase is not AttemptPhase.RESERVED:
                return CreateOutcome(prior, None, "no_resend")
            self._require_new_dispatch(m, o)
            started = mark_dispatch_started(prior, prepared)
            changed = self.c.execute("UPDATE durable_create_attempt SET phase=? WHERE order_id=? "
                                     "AND request_digest=? AND phase='reserved'",
                                     (started.phase.value, oid, started.request_digest)).rowcount
            if changed != 1:
                raise ValueError("Dispatch reservation changed")
            if fault == "before-dispatch-commit":
                raise RuntimeError("Fixture crash")
        # No open local transaction here. If the process disappears, the marker
        # persists and later calls cannot authorize transmission.
        if fault == "after-dispatch-commit":
            raise RuntimeError("Fixture crash")
        try:
            status, raw = self._fake_create(token, oid, prepared, outcome)
        except (TimeoutError, ValueError, sqlite3.Error):
            status, raw = None, None
        if fault == "after-fake-provider":
            raise RuntimeError("Fixture crash")
        decision = classify_create_outcome(started, prepared, http_status=status, raw=raw)
        with self._tx():
            m, o, v = self._prepared_binding(token, oid, prepared)
            if self._attempt(oid) != started:
                raise ValueError("Dispatch state changed")
            candidate = decision.candidate
            if candidate is not None:
                created = self.c.execute("SELECT * FROM durable_mock_create WHERE business_ref=?", (oid,)).fetchone()
                if (not created or tuple(created[k] for k in ("operation_id", "customer", "merchant", "amount_minor")) !=
                        (candidate.operation_id, CUSTOMER, SHOP, v["amount_minor"])
                        or m["operation_id"] is not None or o["provider_status"] is not None):
                    # An uncorroborated/contradictory candidate is review, never bind.
                    decision = classify_create_outcome(started, prepared)
                    candidate = None
                else:
                    self.c.execute("UPDATE durable_order_map SET operation_id=? WHERE order_id=?",
                                   (candidate.operation_id, oid))
            changed = self.c.execute("UPDATE durable_create_attempt SET phase=?, operation_id=? "
                                     "WHERE order_id=? AND request_digest=? AND phase='possibly_sent'",
                                     (decision.attempt.phase.value, decision.attempt.operation_id or None,
                                      oid, started.request_digest)).rowcount
            if changed != 1:
                raise ValueError("Dispatch finalization changed")
            if fault == "before-finalize-commit":
                raise RuntimeError("Fixture crash")
        if fault == "after-finalize-commit":
            raise RuntimeError("Fixture crash")
        return decision
