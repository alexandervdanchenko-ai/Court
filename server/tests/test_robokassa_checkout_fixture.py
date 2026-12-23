"""No provider traffic; form contract and independent signature fixtures."""
from dataclasses import replace
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from admincenter.robokassa_contract import (
    SyntheticMerchant, SyntheticOrder, SyntheticRobokassaLedger,
    SyntheticProviderObservation, ReconcileOutcome, RobokassaContractError,
    verify_result,
)
from admincenter.robokassa_checkout_fixture import (
    SyntheticCheckoutConfig, SyntheticReceiptPolicy, build_synthetic_checkout,
)

OID = "10000000-0000-4000-8000-000000000001"
PASSWORD1 = "synthetic-secret-checkout-only-012345"
PASSWORD2 = "synthetic-secret-result-only-012345"


class RobokassaCheckoutFixtureTests(unittest.TestCase):
    def setUp(self):
        mode = patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "development"})
        mode.start()
        self.addCleanup(mode.stop)
        self.merchant = SyntheticMerchant("synthetic-store", PASSWORD2)
        self.config = SyntheticCheckoutConfig(self.merchant, PASSWORD1, "synthetic-SBP")
        self.order = SyntheticOrder(
            OID, "synthetic-client", "synthetic-store", 81, 200000, "synthetic-fiscal"
        )
        self.policy = SyntheticReceiptPolicy(
            "synthetic-fiscal", "usn_income", "none", "intellectual_activity", "full_payment"
        )

    def form(self, *, config=None, order=None, policy=None):
        f = build_synthetic_checkout(config or self.config, order or self.order, policy or self.policy)
        fields = {k: v[0] for k, v in parse_qs(f.form_body.decode("ascii"), strict_parsing=True).items()}
        return f, fields

    def test_exact_amount_receipt_signature_and_no_secret(self):
        f, fields = self.form()
        self.assertEqual(urlsplit(f.target).hostname, "robokassa-fixture.invalid")
        self.assertEqual(fields["IsTest"], "1")
        self.assertEqual(fields["OutSum"], "2000.00")
        self.assertEqual(fields["InvId"], "81")
        self.assertEqual(fields["Shp_order"], OID)
        self.assertEqual(fields["Shp_environment"], "test")
        self.assertEqual(fields["IncCurrLabel"], "synthetic-SBP")
        self.assertIn(b"Receipt=%257B", f.form_body)
        receipt = json.loads(unquote(fields["Receipt"]), parse_float=Decimal)
        self.assertEqual(receipt["items"][0]["sum"], Decimal("2000.00"))
        self.assertIn("CourtMonitor", receipt["items"][0]["name"])
        self.assertEqual(receipt["items"][0]["quantity"], 1)
        self.assertEqual(receipt["items"][0]["payment_method"], "full_payment")
        self.assertEqual(receipt["items"][0]["payment_object"], "intellectual_activity")
        self.assertEqual(receipt["items"][0]["tax"], "none")
        expected = hashlib.sha256(
            (f"synthetic-store:2000.00:81:{fields['Receipt']}:{PASSWORD1}:"
             f"Shp_environment=test:Shp_order={OID}").encode("utf-8")
        ).hexdigest()
        self.assertEqual(fields["SignatureValue"], expected)
        for secret in (PASSWORD1, PASSWORD2, "synthetic-client"):
            self.assertNotIn(secret, f.form_body.decode("ascii"))
            self.assertNotIn(secret, repr(self.config))
        for unwanted in ("Email", "Recurring", "ResultUrl2", "SuccessUrl2", "FailUrl2", "Token"):
            self.assertNotIn(unwanted, fields)

    def test_order_price_is_injected_not_fixed_2000(self):
        for minor, expected in ((99900, "999.00"), (187000, "1870.00"), (200001, "2000.01"), (1, "0.01")):
            with self.subTest(minor=minor):
                _, fields = self.form(order=replace(self.order, amount_minor=minor))
                self.assertEqual(fields["OutSum"], expected)
                item = json.loads(unquote(fields["Receipt"]), parse_float=Decimal)["items"][0]
                self.assertEqual(item["sum"], Decimal(expected))

    def test_separate_test_passwords_and_no_real_config(self):
        for changed in (
            {"password1": PASSWORD2}, {"password1": "real-password-not-admitted"},
            {"password1": "synthetic-secret-with:colon-012345"},
            {"sbp_alias": "SBP"},
        ):
            with self.subTest(changed=changed), self.assertRaises(RobokassaContractError):
                replace(self.config, **changed)

    def test_mismatched_policy_or_merchant_and_no_advance(self):
        for order in (
            replace(self.order, merchant_id="synthetic-other"),
            replace(self.order, policy_id="synthetic-other"),
        ):
            with self.subTest(order=order), self.assertRaises(RobokassaContractError):
                self.form(order=order)
        with self.assertRaises(RobokassaContractError):
            replace(self.policy, payment_method="full_prepayment")
        with self.assertRaises(RobokassaContractError):
            replace(self.policy, policy_id="real-policy")

    def test_production_denied_at_creation_and_at_use(self):
        with patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "production"}):
            with self.assertRaises(RobokassaContractError):
                self.form()
            with self.assertRaises(RobokassaContractError):
                replace(self.config)

    def test_case_sensitive_callback_uses_password2_and_both_sources(self):
        _, fields = self.form()
        callback = {
            k:fields[k] for k in ("OutSum", "InvId", "Shp_order", "Shp_environment", "IsTest")
        }
        original = (f"2000.00:81:{PASSWORD2}:Shp_environment=test:Shp_order={OID}").encode()
        callback["SignatureValue"] = hashlib.sha256(original).hexdigest()
        body = urlencode(callback).encode("ascii")
        ledger = SyntheticRobokassaLedger(synthetic_storage=True)
        self.addCleanup(ledger.close)
        ledger.stage(self.order)
        with self.assertRaises(RobokassaContractError):
            verify_result(self.merchant, body.replace(callback["SignatureValue"].encode(),
                                                       fields["SignatureValue"].encode()))
        self.assertEqual(ledger.accept_result(self.merchant, body), "OK81")
        self.assertEqual(ledger.credit_count(OID), 0)
        obs = SyntheticProviderObservation(
            "synthetic-store", "test", 81, OID, "synthetic-op-81", 200000, "RUB", "SBP", 0, 100
        )
        self.assertEqual(ledger.reconcile(obs), ReconcileOutcome.SYNTHETIC_CREDITED)
        self.assertEqual(ledger.reconcile(obs), ReconcileOutcome.ALREADY_CREDITED)
        self.assertEqual(ledger.days("synthetic-client"), 30)


if __name__ == "__main__":
    unittest.main()
