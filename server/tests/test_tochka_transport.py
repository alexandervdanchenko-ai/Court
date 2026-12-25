"""Synthetic Tochka HTTP transport tests. No sockets, real bank token or DB."""
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import json
import os
import ssl
import sys
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, HTTPSHandler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from admincenter import tochka_contract as t

TOKEN = "fixture.header.signature"
ORDER = "fixture-order"
OPERATION = "fixture-operation"


def mock_json(build, url, payload, *, content_type="application/json", content_encoding="identity"):
    raw = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
    r = build.return_value.open.return_value.__enter__.return_value
    r.status = 200
    r.geturl.return_value = url
    r.headers = {"Content-Type": content_type, "Content-Length": str(len(raw)),
                 "Content-Encoding": content_encoding}
    r.read1.side_effect = [raw, b""]
    return r


def created(body):
    fields = body["Data"]
    return {"Data": {
        "purpose": fields["purpose"], "status": "CREATED", "amount": fields["amount"],
        "operationId": OPERATION, "paymentLink": "https://merchant.example.invalid/order",
        "merchantId": fields["merchantId"], "paymentLinkId": fields["paymentLinkId"],
        "paymentMode": ["sbp"], "preAuthorization": False, "ttl": fields["ttl"],
        "Client": {"email": "buyer@example.invalid"}}}


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.live = t.TochkaClient(token=TOKEN)
        self.sandbox = t.TochkaClient(sandbox=True, token=t.TEST_TOKEN)

    def test_explicit_token_only_no_environment_fallback(self):
        with patch.dict(os.environ, {"TOCHKA_API_TOKEN": TOKEN}):
            with self.assertRaises(t.TochkaError):
                t.TochkaClient()
        with self.assertRaises(t.TochkaError):
            t.TochkaClient(sandbox=True)
        with self.assertRaises(t.TochkaError):
            t.TochkaClient(token=t.TEST_TOKEN)

    def test_no_ambient_proxy_or_tls_keylog(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://proxy.example.invalid:9999",
                                     "SSLKEYLOGFILE": "fixture-must-not-be-opened"}):
            with patch.object(t, "build_opener") as build:
                t._direct_opener()
        proxy, https, redirect = build.call_args.args
        self.assertIsInstance(proxy, ProxyHandler)
        self.assertEqual(proxy.proxies, {})
        self.assertIsInstance(https, HTTPSHandler)
        self.assertIsInstance(redirect, t._RejectRedirect)
        self.assertEqual(https._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(https._context.check_hostname)
        self.assertIsNone(https._context.keylog_filename)
        self.assertGreaterEqual(https._context.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_get_body_unscoped_history_and_live_writes_denied_before_open(self):
        with patch.object(t, "_direct_opener") as opener:
            for method, path, body in (("GET", t.PAYMENTS, None),
                ("GET", t.CUSTOMERS, {"unexpected": True}),
                ("POST", t.PAYMENTS, {}), ("PUT", t.RETAILERS, None),
                ("GET", t.PAYMENTS + "/../other", None)):
                with self.subTest(method=method,path=path), self.assertRaises(t.TochkaError):
                    self.live._request(method, path, body)
            opener.assert_not_called()

    def test_sandbox_post_only_exact_sbp_body(self):
        good = t._sandbox_body(ORDER, 200001, 30)
        with patch.object(t, "_direct_opener") as opener:
            for key, value in (("paymentMode", ["card"]), ("paymentMode", ["sbp", "card"]),
                               ("merchantId", "123456789012345"), ("customerCode", "bad-code1"),
                               ("preAuthorization", True), ("preAuthorization", 0), ("ttl", True),
                               ("saveCard", True), ("amount", 2000.01), ("redirectUrl", "https://evil.invalid"),
                               ("purpose", "private account data")):
                body = deepcopy(good)
                body["Data"][key] = value
                with self.subTest(key=key), self.assertRaises(t.TochkaError):
                    self.sandbox._request("POST", t.PAYMENTS, body)
            opener.assert_not_called()

    def test_exact_create_request_and_sandbox_receipt_never_link(self):
        body = t._sandbox_body(ORDER, 200001, 30)
        with patch.object(t, "build_opener") as build:
            mock_json(build, t.SANDBOX+t.PAYMENTS, created(body))
            result = self.sandbox.sandbox_create(ORDER, 200001)
        self.assertEqual(result, t.SandboxCreated(ORDER, OPERATION, 200001))
        self.assertFalse(hasattr(result, "paymentLink"))
        self.assertNotIn("buyer", repr(result))
        request = build.return_value.open.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertEqual(request.full_url, t.SANDBOX+t.PAYMENTS)
        self.assertEqual(json.loads(request.data), body)
        self.assertNotIn("Authorization", request.headers)
        self.assertEqual(request.unredirected_hdrs.get("Authorization"), "Bearer " + t.TEST_TOKEN)
        self.assertEqual(build.return_value.open.call_args.kwargs["timeout"], t.REQUEST_TIMEOUT)

    def test_sandbox_response_mismatch_not_a_reference(self):
        body = t._sandbox_body(ORDER, 200001, 30)
        for key, value in (("status", "APPROVED"), ("amount", "2000.00"),
                           ("operationId", "../x"), ("paymentLinkId", "wrong-order"),
                           ("merchantId", "123456789012345"), ("paymentMode", ["card"]),
                           ("paymentMode", ["sbp","card"]), ("preAuthorization", 0),
                           ("purpose", "wrong"), ("ttl", True),
                           ("paymentLink", "http://merchant.example.invalid/"),
                           ("paymentLink", "https://user@merchant.example.invalid"),
                           ("paymentLink", "https://merchant.example.invalid:8888/")):
            reply = created(body)
            reply["Data"][key] = value
            with self.subTest(key=key), patch.object(self.sandbox, "_request", return_value=reply):
                with self.assertRaises(t.TochkaError):
                    self.sandbox.sandbox_create(ORDER, 200001)

    def test_operation_projection_keeps_history_not_sensitive_fields(self):
        row = {"operationId": OPERATION, "amount": "2000.01", "paymentLinkId": ORDER,
               "customerCode": "1234567ab", "merchantId": "200000000001097",
               "status": "APPROVED", "paymentType": "sbp", "transactionId": "fixture-txn",
               "paidAt": "2026-12-25T12:00:00Z", "paymentMode": ["sbp"],
               "Order": [{"orderId": "receipt-id", "type": "approval", "amount": "2000.01",
                          "time": "2026-12-25T12:00:00Z", "Client": {"email":"p@example.invalid"}}],
               "Client": {"email": "buyer@example.invalid"},
               "paymentLink": "https://merchant.example.invalid/link",
               "CofToken": {"tokenCardId": "not-ours"}}
        with patch.object(t, "build_opener") as build:
            mock_json(build, t.LIVE+t.PAYMENTS+"/"+OPERATION, {"Data":{"Operation":[row]}})
            result = self.live.operation(OPERATION)["Data"]["Operation"][0]
        self.assertEqual(result["paymentLinkId"], ORDER)
        self.assertEqual(result["paidAt"], row["paidAt"])
        self.assertEqual(result["Order"][0], {k: row["Order"][0][k] for k in ("orderId","type","amount","time")})
        self.assertNotIn("example.invalid", repr(result))
        self.assertNotIn("CofToken", result)

    def test_operation_info_rejects_wrong_duplicate_or_malformed_history(self):
        row = {"operationId": OPERATION, "Order": []}
        for values in ([], [row,row], [{**row,"operationId":"other"}],
                       [{"operationId":OPERATION}], [{**row,"Order":{}}],
                       [{**row,"Order":[{"orderId":"not-enough"}]}],
                       [{**row,"transactionId":{"private":"data"}}]):
            with self.subTest(values=values), patch.object(self.live,"_request", return_value={"Data":{"Operation":values}}):
                with self.assertRaises(t.TochkaError):
                    self.live.operation(OPERATION)

    def test_wrong_final_origin_type_encoding_length_rejected(self):
        url = t.LIVE+t.RETAILERS
        for changes in ({"url": "https://evil.invalid/api"},
                        {"type": "text/html"},{"encoding":"gzip"},{"length":"1000000000"},
                        {"length":"1"},{"length":"invalid"}):
            with self.subTest(changes=changes), patch.object(t, "build_opener") as build:
                resp = mock_json(build, url, {"Data":{}})
                if "url" in changes: resp.geturl.return_value = changes["url"]
                if "type" in changes: resp.headers["Content-Type"] = changes["type"]
                if "encoding" in changes: resp.headers["Content-Encoding"] = changes["encoding"]
                if "length" in changes: resp.headers["Content-Length"] = changes["length"]
                with self.assertRaises(t.TochkaError):
                    self.live.retailers()

    def test_over_limit_duplicate_json_and_cutoff(self):
        url = t.LIVE+t.RETAILERS
        with patch.object(t,"build_opener") as build:
            resp=mock_json(build,url,b'{"Data":{"x":1,"x":2}}')
            with self.assertRaises(t.TochkaError): self.live.retailers()
        with patch.object(t,"build_opener") as build:
            resp=mock_json(build,url,b"{}")
            resp.headers.pop("Content-Length")
            resp.read1.side_effect=[b"x"*(t.MAX_JSON+1)]
            with self.assertRaises(t.TochkaError): self.live.retailers()
        with patch.object(t,"build_opener") as build:
            mock_json(build,url,{"Data":{}})
            with patch.object(t,"monotonic",side_effect=[0, 0, t.REQUEST_TIMEOUT]):
                with self.assertRaises(t.TochkaError): self.live.retailers()

    def test_no_retry_or_secret_in_exceptions(self):
        for exc in (URLError("fixture confidential token"), HTTPError("https://evil.invalid/secret",503,
                                            "fixture confidential token",None,None),
                    TimeoutError("fixture confidential token")):
            with self.subTest(exc=type(exc).__name__), patch.object(t,"build_opener") as build:
                build.return_value.open.side_effect=exc
                with self.assertRaises(t.TochkaError) as cm:
                    self.live.retailers()
                self.assertNotIn("confidential",str(cm.exception))
                self.assertNotIn("evil.invalid",str(cm.exception))
                build.return_value.open.assert_called_once()


if __name__ == "__main__":
    unittest.main()
