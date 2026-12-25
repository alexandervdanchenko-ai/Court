"""Pure synthetic tests. No network, server, credentials, or DB."""
import copy
from dataclasses import replace
from decimal import Decimal
import os
import unittest
from unittest.mock import patch

from admincenter.tochka_fiscal_wire import (FiscalWireError, SyntheticReceiptLink,
    WITH_RECEIPT_PATH, build_receipt_link, read_operation, RefundReference)


class FiscalWireTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "development"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.e = SyntheticReceiptLink("123456789", "200000000000001", "fixture-order",
            200000, 30, "synthetic-policy", "usn_income", "none", "full_payment",
            "service", "Учебная оплата подписки 30 дней", "Учебный доступ CourtMonitor",
            "buyer@example.invalid")
        self.r = {"merchantId": self.e.merchant_id, "status": "REG", "isActive": True,
                  "paymentModes": ["card", "sbp"], "cashbox": {"synthetic": True}}
        self.body = build_receipt_link(self.e, self.r, synthetic=True)
        self.op = "fixture-bank-operation"

    def operation(self, status="APPROVED", refund=()):
        d = copy.deepcopy(self.body["Data"])
        d.update(operationId=self.op, status=status, paymentType="sbp", transactionId="fixture-txn")
        d["Order"] = [{"orderId": "fixture-payment", "type": "approval",
                       "amount": "2000.00", "time": "2026-01-01T10:00:00+00:00"}]
        for n, minor in enumerate(refund):
            d["Order"].append({"orderId": f"fixture-refund-{n}", "type": "refund",
                              "amount": minor, "time": "2026-01-01T11:00:00+00:00"})
        return {"Data": {"Operation": [d]}}

    def observe(self, response):
        return read_operation(self.e, self.op, response, synthetic=True)

    def test_exact_fiscal_request_and_money(self):
        self.assertEqual(WITH_RECEIPT_PATH, "/acquiring/v1.0/payments_with_receipt")
        d = self.body["Data"]
        self.assertEqual(d["amount"], "2000.00")
        self.assertEqual(d["paymentMode"], ["sbp"])
        self.assertIs(d["saveCard"], False)
        self.assertIs(d["preAuthorization"], False)
        self.assertEqual(d["Client"], {"email": "buyer@example.invalid"})
        self.assertEqual(d["Items"], [{
            "name": self.e.item_name, "amount": "2000.00", "quantity": 1,
            "vatType": "none", "paymentMethod": "full_payment",
            "paymentObject": "service", "measure": "шт."}])
        self.assertNotIn("receipt_email", repr(self.e))
        self.assertNotIn("buyer@example.invalid", repr(self.e))

    def test_no_default_or_production(self):
        with self.assertRaises(FiscalWireError):
            build_receipt_link(self.e, self.r)
        with patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "production"}):
            with self.assertRaises(FiscalWireError):
                build_receipt_link(self.e, self.r, synthetic=True)
            with self.assertRaises(FiscalWireError):
                self.observe(self.operation())

    def test_explicit_tax_and_contact_and_nonfree_period(self):
        for changed in (
            {"tax_system": ""}, {"vat_type": "automatic"}, {"payment_object": None},
            {"payment_method": "full_prepayment"}, {"policy_id": "prod-policy"},
            {"amount_minor": 0}, {"amount_minor": True}, {"amount_minor": 200000.0},
            {"period_days": 7}, {"period_days": True},
            {"receipt_email": "a@real.example"}, {"receipt_email": "a\n@example.invalid"},
            {"receipt_email": ""}, {"purpose": "x"*141}, {"item_name": "x"*257},
            {"ttl_minutes": 44641}, {"merchant_id": "MA1234567890"}, {"order_id": "x"*46},
        ):
            with self.subTest(changed=list(changed)), self.assertRaises(FiscalWireError):
                replace(self.e, **changed)

    def test_cashbox_and_sbp_merchant_required(self):
        for changed in ({"merchantId": "other"}, {"status": "NEW"}, {"isActive": 1},
                        {"isActive": False}, {"paymentModes": ["card"]},
                        {"paymentModes": "sbp"}, {"cashbox": None}, {"cashbox": {}},
                        {"cashbox": True}):
            with self.subTest(changed=changed), self.assertRaises(FiscalWireError):
                build_receipt_link(self.e, {**self.r, **changed}, synthetic=True)

    def test_approved_is_never_fiscal_registered(self):
        r = self.operation()
        r["Data"]["Operation"][0]["receiptId"] = "unverified-claim"
        r["Data"]["Operation"][0]["receiptStatus"] = "registered"
        result = self.observe(r)
        self.assertEqual(result.financial_status, "APPROVED")
        self.assertEqual(result.approval_order_id, "fixture-payment")
        self.assertEqual(result.receipt_status, "unknown")
        self.assertNotIn("buyer@example.invalid", repr(result))
        self.assertNotIn("unverified-claim", repr(result))

    def test_receipt_instruction_readback_exact(self):
        for changed in (
            {"paymentLinkId": None}, {"merchantId": "other"}, {"customerCode": "other"},
            {"operationId": "other"}, {"amount": "1999.99"}, {"amount": 2000.0},
            {"amount": "2000.001"}, {"paymentType": "digitalRuble"}, {"paymentType": "card"},
            {"paymentMode": ["sbp", "card"]}, {"taxSystemCode": "osn"},
            {"Client": {"email": "different@example.invalid"}}, {"Client": {}},
            {"preAuthorization": True}, {"Items": []}, {"Supplier": {}},
        ):
            r = self.operation()
            r["Data"]["Operation"][0].update(changed)
            with self.subTest(changed=list(changed)), self.assertRaises(FiscalWireError):
                self.observe(r)

    def test_item_fields_match(self):
        for changed in (
            {"vatType": "vat22"}, {"paymentMethod": "full_prepayment"},
            {"paymentObject": "work"}, {"quantity": True}, {"quantity": 2},
            {"amount": "1000.00"}, {"name": "other"}, {"measure": "дн."}, {"Supplier": {}},
        ):
            r = self.operation()
            r["Data"]["Operation"][0]["Items"][0].update(changed)
            with self.subTest(changed=changed), self.assertRaises(FiscalWireError):
                self.observe(r)

    def test_optional_currency_echo_never_overrides_rubles(self):
        def targets(response):
            row = response["Data"]["Operation"][0]
            return (row, row["Items"][0], row["Order"][0], row["Order"][1])

        original = self.operation("REFUNDED_PARTIALLY", ("500.00",))
        self.assertEqual(self.observe(original).receipt_status, "unknown")
        explicit = self.operation("REFUNDED_PARTIALLY", ("500.00",))
        for target in targets(explicit):
            target.update(currency="RUB", currencyCode="RUB")
        self.assertEqual(self.observe(explicit), self.observe(original))
        for index in range(4):
            for key in ("currency", "currencyCode"):
                for invalid in ("USD", "EUR", "rub", None, 643):
                    row = self.operation("REFUNDED_PARTIALLY", ("500.00",))
                    targets(row)[index][key] = invalid
                    with self.subTest(index=index, key=key, invalid=invalid), self.assertRaises(FiscalWireError):
                        self.observe(row)
            row = self.operation("REFUNDED_PARTIALLY", ("500.00",))
            targets(row)[index].update(currency="RUB", currencyCode="USD")
            with self.subTest(index=index, conflicting=True), self.assertRaises(FiscalWireError):
                self.observe(row)

    def test_partial_and_full_refunds_financial_only(self):
        partial = self.observe(self.operation("REFUNDED_PARTIALLY", ("500.00",)))
        full = self.observe(self.operation("REFUNDED", (Decimal("500.00"), 1500)))
        self.assertEqual(partial.refunds, (RefundReference("fixture-refund-0", 50000),))
        self.assertEqual(sum(r.amount_minor for r in full.refunds), 200000)
        self.assertEqual((partial.receipt_status, full.receipt_status), ("unknown", "unknown"))

    def test_refund_ambiguity_fails_closed(self):
        for status, refunds in (("APPROVED", ("1.00",)), ("REFUNDED", ("1.00",)),
                                ("REFUNDED_PARTIALLY", ("2000.00",)),
                                ("REFUNDED_PARTIALLY", ("2000.01",)),
                                ("REFUNDED_PARTIALLY", ("0.00",)),
                                ("REFUNDED_PARTIALLY", ("0.001",)),
                                ("ON-REFUND", ("1.00",))):
            with self.subTest(status=status, refunds=refunds), self.assertRaises(FiscalWireError):
                self.observe(self.operation(status, refunds))
        for changed in ({"orderId": "fixture-payment"}, {"type": "authorized"},
                        {"time": "2026-01-01"}, {"amount": -1}):
            r = self.operation("REFUNDED_PARTIALLY", ("1.00",))
            r["Data"]["Operation"][0]["Order"][1].update(changed)
            with self.subTest(changed=changed), self.assertRaises(FiscalWireError):
                self.observe(r)

    def test_duplicate_operation_and_missing_approval(self):
        r = self.operation()
        r["Data"]["Operation"].append(copy.deepcopy(r["Data"]["Operation"][0]))
        with self.assertRaises(FiscalWireError):
            self.observe(r)
        r = self.operation()
        r["Data"]["Operation"][0]["Order"] = []
        with self.assertRaises(FiscalWireError):
            self.observe(r)

    def test_created_is_never_payment_or_receipt_proof(self):
        r = self.operation("CREATED")
        row = r["Data"]["Operation"][0]
        row.pop("paymentType")
        row.pop("transactionId")
        row["Order"] = []
        result = self.observe(r)
        self.assertIsNone(result.approval_order_id)
        self.assertEqual(result.receipt_status, "unknown")


if __name__ == "__main__":
    unittest.main()
