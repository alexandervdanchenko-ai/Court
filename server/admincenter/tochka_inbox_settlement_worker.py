"""Offline durable inbox → independent durable settlement bridge.

This fixture has no production endpoint/worker schedule. The callback never
provides ledger evidence. Inbox ACK and settlement are separate transactions.
"""
import sqlite3
from pathlib import Path
from .tochka_contract import ExpectedOrder
from .tochka_webhook_inbox_fixture import DurableFixtureInbox, Claim, InboxError, DIR_PREFIX, DB_NAME
from .tochka_durable_settlement import DurableSettlement
from .tochka_settlement_lab import CUSTOMER, SHOP

WIRE_CUSTOMER = "1234567ab"
WIRE_MERCHANT = "200000000001097"


class InboxSettlementWorker:
    def __init__(self, inbox, settlement, token):
        if type(inbox) is not DurableFixtureInbox or type(settlement) is not DurableSettlement:
            raise ValueError("Synthetic durable fixtures required")
        p=inbox.path
        if (p.name!=DB_NAME or not p.parent.name.startswith(DIR_PREFIX)
            or p.parent.parent!=Path("/tmp").resolve(strict=True)
            or p.resolve(strict=True)!=p):
            raise ValueError("Synthetic inbox path required")
        self.inbox,self.settlement,self.token=inbox,settlement,token
        self._bind(inbox.expected)

    def _bind(self, expected):
        if type(expected) is not ExpectedOrder or expected!=self.inbox.expected:
            raise ValueError("Unknown reconciliation binding")
        lab=self.settlement
        # The authenticated durable order snapshot is the only authority for
        # mapping the wire fixture's two dummy identity literals to the
        # separately pinned synthetic registry's identity literals.
        with lab._tx():
            m,o,v=lab._bound(self.token,expected.order_id)
            r=lab.c.execute("SELECT * FROM durable_mock_create WHERE business_ref=?",
                            (m["business_ref"],)).fetchone()
            if (not r or (expected.customer_code,expected.merchant_id)!=(WIRE_CUSTOMER,WIRE_MERCHANT)
                or (expected.order_id,expected.operation_id,expected.amount_minor)!=(
                    m["business_ref"],m["operation_id"],v["amount_minor"])
                or (r["business_ref"],r["operation_id"],r["customer"],r["merchant"],r["amount_minor"])!=(
                    m["business_ref"],m["operation_id"],CUSTOMER,SHOP,v["amount_minor"])):
                raise ValueError("Fixture order/operation/merchant mismatch")

    def _active(self, claim, now):
        if type(claim) is not Claim or claim.expected!=self.inbox.expected:
            return False
        with self.inbox._tx(now) as (_,row):
            return (row["state"]=="leased" and row["generation"]==claim.generation
                    and row["lease_token"]==claim.token and now<row["lease_until"])

    def run_once(self, *, fault=None):
        """Consume one leased trigger/poll. Never uses the raw webhook claim."""
        now=self.settlement.ac.now()
        self._bind(self.inbox.expected)
        claim=self.inbox.claim(now)
        if claim is None:
            return "idle_or_held"
        return self.process_claim(claim,fault=fault)

    def process_claim(self, claim, *, fault=None):
        lab=self.settlement
        now=lab.ac.now()
        if not self._active(claim,now):
            return "stale_no_work"
        if fault=="after_claim":
            raise RuntimeError("Fixture interrupted after claim")
        try:
            self._bind(claim.expected)
            # Reads typed, independently populated mock bank and fiscal
            # registries inside the settlement transaction. No callback body,
            # normalized status, receipt flag, raw GET, bearer or network.
            result=lab.reconcile(self.token,claim.expected.order_id,
                                 fault="before-settlement-commit" if fault=="before_ledger_commit" else None)
        except sqlite3.OperationalError:
            result="retry"
        except (ValueError,sqlite3.IntegrityError):
            result="review"
        if fault=="after_ledger_commit":
            # Safe at-least-once: replay must reread the registry and find
            # exactly the prior credit. No cross-database atomicity claimed.
            raise RuntimeError("Fixture interrupted before inbox finish")
        disposition=("candidate" if result in ("credited","already-credited","canceled")
                     else "retry" if result in ("pending","pending-create","awaiting-fiscal","retry")
                     else "review")
        now=lab.ac.now()
        if not self.inbox.finish(claim,now,disposition):
            # A stale lease may finish the independently authorized ledger
            # transaction, but must never complete a newer inbox generation.
            # The next lease reconciles idempotently; it cannot double-credit.
            return "stale_completion"
        return result
