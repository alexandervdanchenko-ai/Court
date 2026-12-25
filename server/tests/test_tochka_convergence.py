"""Synthetic entry-point tests for merged HTTP transport and readback gates."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import ssl
import sys
import unittest
from unittest.mock import patch
from urllib.request import Request

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from admincenter import tochka_contract as t
from test_tochka_transport import mock_json, TOKEN


def fixture_certificate(ca):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Synthetic CA only")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-timedelta(days=1)).not_valid_after(now+timedelta(days=1))
            .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode(), cert.public_bytes(serialization.Encoding.DER)


class ConvergenceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ca, cls.der = fixture_certificate(True)
        cls.leaf, _ = fixture_certificate(False)

    def setUp(self):
        self.expected = t.ExpectedOrder("1234567ab", "200000000001097", "synthetic-order",
                                        "synthetic-operation", 200000)
        self.client = t.TochkaClient(token=TOKEN, ca_bundle_pem=self.ca)
        self.url = t.LIVE + t.PAYMENTS + "/" + self.expected.operation_id
        self.row = {"customerCode":self.expected.customer_code,"merchantId":self.expected.merchant_id,
                    "paymentLinkId":self.expected.order_id,"operationId":self.expected.operation_id,
                    "amount":"2000.00","status":"APPROVED","paymentType":"sbp","paymentMode":["sbp"],
                    "paymentId":"synthetic-payment","transactionId":"synthetic-transaction",
                    "createdAt":"2026-12-25T12:00:00Z","paidAt":"2026-12-25T12:01:00Z",
                    "preAuthorization":False,
                    "Order":[{"orderId":"synthetic-approval","type":"approval","amount":"2000.00",
                              "time":"2026-12-25T12:01:00Z"}]}

    def assert_scoped_context(self, build):
        context = build.call_args.args[1]._context
        # Some managed Python executors prepopulate a policy CA when an
        # SSLContext is constructed. Do not remove platform-policy trust.
        # Our code adds only the explicitly passed PEM to this fresh context,
        # not system defaults or a global/shared trust store.
        baseline = set(ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT).get_ca_certs(binary_form=True))
        self.assertEqual(set(context.get_ca_certs(binary_form=True)), baseline | {self.der})
        self.assertNotIn(self.der, baseline)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertIsNone(context.keylog_filename)
        self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_scoped_ca_only_and_full_readback_entry(self):
        with patch.object(t,"build_opener") as build:
            mock_json(build,self.url,{"Data":{"Operation":[self.row]}})
            result = self.client.operation(self.expected.operation_id)
            self.assert_scoped_context(build)
        candidate = t.get_payment_candidate(result,self.expected)
        self.assertEqual(candidate.expected,self.expected)
        self.assertEqual(candidate.method,"sbp")
        self.assertEqual(t.normalize_status(result,self.expected),"sbp_approved_candidate")
        self.assertEqual(candidate.receipt_binding(),
                         t.get_payment_candidate({"Data":{"Operation":[self.row]}},self.expected).receipt_binding())

    def test_projection_never_erases_contradictory_evidence(self):
        # Before convergence, projection silently dropped currencies and explicit
        # null preAuthorization; both could become approved candidates.
        for patch_fields in ({"currency":"USD"},{"currencyCode":"EUR"},{"currency":None},
                             {"preAuthorization":None},{"preAuthorization":True},
                             {"paymentMode":["sbp","card"]},{"paymentId":None},
                             {"Order":self.row["Order"]+[{"orderId":"refund","type":"refund",
                                                         "amount":"0.01","time":"2026-12-25T12:02:00Z"}]}):
            with self.subTest(fields=patch_fields),patch.object(t,"build_opener") as build:
                mock_json(build,self.url,{"Data":{"Operation":[{**self.row,**patch_fields}]}})
                with self.assertRaises(t.TochkaError):
                    t.get_payment_candidate(self.client.operation(self.expected.operation_id),self.expected)

    def test_public_key_scoped_no_auth_and_origin_restriction(self):
        with patch.object(t,"build_opener") as build:
            mock_json(build,t.PUBLIC_KEY,{"kty":"RSA","n":"synthetic","e":"AQAB"})
            t.fetch_public_key(ca_bundle_pem=self.ca)
            self.assert_scoped_context(build)
            request=build.return_value.open.call_args.args[0]
            self.assertNotIn("Authorization",request.unredirected_hdrs)
            self.assertNotIn("Authorization",request.headers)
        for url in ("https://enter.tochka.com.evil.invalid/uapi/x",
                    "http://enter.tochka.com/uapi/x",
                    "https://enter.tochka.com:443/uapi/x"):
            with self.subTest(url=url),patch.object(t,"build_opener") as build:
                with self.assertRaises(t.TochkaError):
                    t._open_json(Request(url),ca_bundle_pem=self.ca)
                build.assert_not_called()

    def test_ca_invalid_never_falls_back(self):
        # Generate disposable test-only key material in memory; no embedded
        # private PEM marker, real credential, key file or scanner exception.
        fixture_private = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()).decode("ascii")
        for bad in ("", "not pem", self.leaf, self.ca+"junk", self.ca+fixture_private, b"fixture", True):
            with self.subTest(kind=type(bad)),patch.object(t,"build_opener") as build:
                with self.assertRaises(t.TochkaError):
                    t.TochkaClient(token=TOKEN,ca_bundle_pem=bad)
                with self.assertRaises(t.TochkaError):
                    t.fetch_public_key(ca_bundle_pem=bad)
                build.assert_not_called()

    def test_no_production_payment_creation_even_with_scoped_ca(self):
        with patch.object(t,"build_opener") as build:
            with self.assertRaises(t.TochkaError):
                self.client.sandbox_create("synthetic-order",200000)
            with self.assertRaises(t.TochkaError):
                self.client._request("POST",t.PAYMENTS,{})
            build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
