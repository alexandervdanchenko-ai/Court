"""Metadata-only configuration tests; no credentials, provider, or DB."""
import unittest
from admincenter import tochka_production_readiness as R


class ReadinessTests(unittest.TestCase):
    def config(self):
        # Fabricated metadata shape, never a bank merchant or approved origin.
        return dict(enabled=False,api_base="https://enter.tochka.com/uapi",
            customer_code="Fict00001",merchant_id="200000000009991",seller_inn="0000000000",
            seller_kpp="000000000",policy_id="reviewed-policy-shape",
            policy_evidence_digest="a"*64,terms_version="terms-v1",terms_sha256="b"*64,
            approval_ref="approval-shape",tariff_version=1,amount_minor=200000,period_days=30,
            currency="RUB",payment_mode="manual_sbp",auto_renew=False,receipt_delivery="bank",
            tax_system="usn_income",vat_type="none",payment_object="service",payment_method="full_payment",
            payment_link_origins=["https://payment-domain-not-configured.invalid"],payment_ttl_minutes=30,
            credential_name="tochka-jwt")
    def test_placeholder_origin_not_approved(self):
        self.assertEqual(R.inspect_metadata(self.config()).reason,"placeholder_link_origin")
    def test_enable_and_secret_never_admitted(self):
        for changes in ({"enabled": True},{"jwt":"fixture-only-not-secret"},{"credential_name":"other"}):
            v=self.config();v.update(changes)
            self.assertFalse(R.inspect_metadata(v).activation_allowed)
            self.assertFalse(R.inspect_metadata(v).metadata_valid)
    def test_malformed_policy_and_terms_never_ready(self):
        for changes in ({"seller_inn":"bad"},{"merchant_id":"bad"},{"tax_system":"osn"},
                        {"payment_method":"full_prepayment"},{"auto_renew":True},
                        {"receipt_delivery":"local"},{"terms_sha256":"bad"},
                        {"period_days":7},{"payment_ttl_minutes":True}):
            v=self.config();v.update(changes)
            out=R.inspect_metadata(v)
            self.assertFalse(out.metadata_valid);self.assertFalse(out.activation_allowed)
    def test_even_valid_shape_has_no_production_authority(self):
        # Syntax-only host projection (not a verified or recommended bank URL).
        v=self.config();v["payment_link_origins"]=["https://not-configured-pay.courtmonitor.ru"]
        out=R.inspect_metadata(v)
        self.assertTrue(out.metadata_valid)
        self.assertFalse(out.activation_allowed)
        self.assertEqual(out.reason,"reviewed_production_transport_absent")
