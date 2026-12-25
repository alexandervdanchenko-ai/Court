"""Offline composition of exact fiscal wire + canonical settlement fixtures.

The registries below are controlled by tests, not HTTP inputs or credentials.
No route, transport, production migration or fiscal proof conversion.
"""
from .tochka_fiscal_wire import SyntheticReceiptLink, build_receipt_link, read_operation
from .tochka_settlement_lab import TochkaSettlementLab, BankReadback

class WireSettlementRehearsal:
    def __init__(self, lab):
        if type(lab) is not TochkaSettlementLab:
            raise ValueError("Synthetic settlement lab required")
        lab._guard()
        self.lab = lab
        self.raw = {}
        self.expected = {}
        self.identities = {}
        self.order_identities = {}

    def _bound(self, token, order_id):
        account = self.lab._owner(token)
        b = self.lab._orders.get(order_id)
        if b is None or (account["id"], account["firm_id"]) != (b.quote.account_id, b.quote.firm_id):
            raise ValueError("Unknown fixture order")
        self.lab._validate_order(b)
        return b, account

    def link(self, token, order_id):
        b, account = self._bound(token, order_id)
        # Explicit illustrative values, not the agency's fiscal policy.
        expected = SyntheticReceiptLink("123456789", "200000000000001",
            b.order_id, b.quote.amount_minor, 30, "synthetic-fiscal-policy",
            "usn_income", "none", "full_payment", "service",
            "Synthetic CourtMonitor subscription", "Synthetic access",
            account["email"])
        retailer = {"merchantId": expected.merchant_id, "status": "REG",
            "isActive": True, "paymentModes": ["sbp"], "cashbox": {"synthetic": True}}
        body = build_receipt_link(expected, retailer, synthetic=True)
        self.expected[b.operation_id] = expected
        return body

    def reconcile(self, token, order_id):
        b, _ = self._bound(token, order_id)
        # Old normalized proof must never survive missing/invalid new evidence.
        self.lab.bank.operations.pop(b.operation_id, None)
        expected = self.expected.get(b.operation_id)
        fixture = self.raw.get(b.operation_id)
        if expected is None or fixture is None:
            return "pending"
        observed_at, response = fixture
        result = read_operation(expected, b.operation_id, response, synthetic=True)
        if result.approval_order_id is None:
            # A link alone has no confirmed payment identity. Never fabricate one.
            return "pending"
        transaction_id = response["Data"]["Operation"][0]["transactionId"]
        approval_id = result.approval_order_id
        pair = (transaction_id, approval_id)
        if order_id in self.order_identities and self.order_identities[order_id] != pair:
            raise ValueError("Fixture provider identity changed")
        for key in (("transaction", transaction_id), ("approval", approval_id)):
            if key in self.identities and self.identities[key] != order_id:
                raise ValueError("Duplicate fixture provider identity")
        # BankReadback's stricter synthetic ID/time checks still apply.
        p = BankReadback(order_id, b.operation_id, transaction_id,
            expected.amount_minor, observed_at, "approved", True,
            refunded_minor=sum(refund.amount_minor for refund in result.refunds))
        self.lab.bank.operations[b.operation_id] = p
        state = self.lab.reconcile(token, order_id)
        self.order_identities[order_id] = pair
        for key in (("transaction", transaction_id), ("approval", approval_id)):
            self.identities[key] = order_id
        return state
