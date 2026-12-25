"""Изолированные тесты: без сети, реальных реквизитов и БД."""
import base64
import json
from decimal import Decimal
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from admincenter.tochka_contract import (ExpectedOrder, TochkaClient, TochkaError,
    LIVE, SANDBOX, TEST_TOKEN, CUSTOMERS, RETAILERS, PAYMENTS, _parse_json, _minor,
    normalize_status, verify_notice, fetch_public_key, PUBLIC_KEY, _RejectRedirect, SandboxCreated)


def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=")


def enc(obj):
    return b64(json.dumps(obj, separators=(",", ":")).encode())


def number(n):
    return b64(n.to_bytes((n.bit_length()+7)//8,"big")).decode()


def response_for(build, url, payload):
    raw = json.dumps(payload).encode()
    response = build.return_value.open.return_value.__enter__.return_value
    response.status = 200
    response.geturl.return_value = url
    response.headers = {"Content-Type": "application/json", "Content-Length": str(len(raw))}
    response.read1.side_effect = [raw, b""]
    return response


def created(body):
    data = body["Data"]
    return {"Data": {
        "purpose": data["purpose"], "status": "CREATED", "amount": data["amount"],
        "operationId": "synthetic-operation", "paymentLink": "https://merchant.example.invalid/order",
        "merchantId": data["merchantId"], "preAuthorization": False, "ttl": data["ttl"],
        "paymentLinkId": data["paymentLinkId"], "paymentMode": ["sbp"]}}


class TochkaContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = cls.key.public_key().public_numbers()
        cls.jwk = {"kty":"RSA", "n":number(public.n), "e":number(public.e)}

    def setUp(self):
        self.expected = ExpectedOrder("1234567ab", "200000000001097", "synthetic-order", "synthetic-operation", 99900)
        self.observed = {"customerCode": self.expected.customer_code, "merchantId": self.expected.merchant_id,
                         "operationId": self.expected.operation_id, "paymentLinkId": self.expected.order_id,
                         "amount": "999.00", "status": "APPROVED", "paymentType": "sbp",
                         "transactionId": "synthetic-transaction", "webhookType": "acquiringInternetPayment"}

    def token(self, value=None, header=None):
        base = enc(header if header is not None else {"alg":"RS256","typ":"JWT"}) + b"." + enc(value if value is not None else self.observed)
        signature = self.key.sign(base, padding.PKCS1v15(), hashes.SHA256())
        return base+b"."+b64(signature)

    def status(self, value=None):
        return normalize_status({"Data":{"Operation":[value if value is not None else self.observed]}}, self.expected)

    def test_exact_payment_is_candidate_only(self):
        self.assertEqual(self.status(), "sbp_approved_candidate")

    def test_wrong_immutable_fields_fail(self):
        for field in ("customerCode", "merchantId", "operationId", "paymentLinkId", "amount"):
            with self.subTest(field=field), self.assertRaises(TochkaError):
                self.status({**self.observed, field:"bad"})

    def test_digital_ruble_card_and_missing_type_review(self):
        for mode in ("digitalRuble", "card", None):
            with self.subTest(mode=mode):
                self.assertEqual(self.status({**self.observed,"paymentType":mode}),"review")

    def test_pending_refund_and_expired_not_approved(self):
        for state in ("CREATED", "AUTHORIZED", "WAIT_FULL_PAYMENT"):
            self.assertEqual(self.status({**self.observed,"status":state}),"pending")
        for state in ("REFUNDED", "REFUNDED_PARTIALLY", "ON-REFUND", "EXPIRED", "unknown", None):
            self.assertEqual(self.status({**self.observed,"status":state}),"review")

    def test_missing_transaction_review(self):
        self.assertEqual(self.status({**self.observed,"transactionId":None}),"review")

    def test_ambiguous_get_rejected(self):
        for v in ([], [self.observed]*2, {}, ["not-object"]):
            with self.assertRaises(TochkaError):
                normalize_status({"Data":{"Operation":v}}, self.expected)

    def test_minor_amounts_exact(self):
        for v in ("999.00", "999.0000", Decimal("999.00"), 999):
            self.assertEqual(_minor(v), 99900)
        for v in (True, 999.0, "999.001", "NaN", "0", "1e3", "-1", "0001", None):
            with self.subTest(value=v), self.assertRaises(TochkaError):
                _minor(v)

    def test_duplicate_json_rejected(self):
        with self.assertRaises(TochkaError):
            _parse_json(b'{"status": "CREATED", "status": "APPROVED"}')

    def test_valid_signed_notice_only_triggers_reconciliation(self):
        self.assertEqual(verify_notice(self.token(), self.jwk, self.expected), "reconcile_required")

    def test_bad_signature_and_changed_payload_rejected(self):
        parts = self.token().split(b".")
        parts[1] = enc({**self.observed,"amount":"1.00"})
        with self.assertRaises(TochkaError):
            verify_notice(b".".join(parts), self.jwk, self.expected)

    def test_algorithm_confusion_and_jku_rejected(self):
        for header in ({"alg":"none"}, {"alg":"HS256"}, {"alg":"RS256","jku":"https://example.invalid"}):
            with self.assertRaises(TochkaError):
                verify_notice(self.token(header=header), self.jwk, self.expected)

    def test_signed_notice_wrong_order_missing_order_or_event_rejected(self):
        for payload in ({**self.observed,"paymentLinkId":"other"},
                        {k:v for k,v in self.observed.items() if k != "paymentLinkId"},
                        {**self.observed,"webhookType":"incomingPayment"}):
            with self.assertRaises(TochkaError):
                verify_notice(self.token(payload),self.jwk,self.expected)

    def test_signed_notice_nonsbp_and_authorized_review(self):
        for payload in ({**self.observed,"paymentType":"digitalRuble"}, {**self.observed,"status":"AUTHORIZED"}):
            self.assertEqual(verify_notice(self.token(payload),self.jwk,self.expected),"review")

    def test_live_cannot_post_even_if_sandbox_method_called(self):
        client = TochkaClient(token="synthetic.header.signature")
        with patch("admincenter.tochka_contract.build_opener") as opener:
            with self.assertRaises(TochkaError):
                client.sandbox_create("synthetic-order",99900)
            with self.assertRaises(TochkaError):
                client._request("POST",PAYMENTS,{})
            with self.assertRaises(TochkaError):
                client._request("PUT","/webhook/v1.0/synthetic",{})
            opener.assert_not_called()

    def test_sandbox_rejects_live_token_and_live_rejects_sandbox(self):
        with self.assertRaises(TochkaError):
            TochkaClient(sandbox=True,token="synthetic.header.signature")
        with self.assertRaises(TochkaError):
            TochkaClient(token=TEST_TOKEN)

    def test_sandbox_payload_no_card_no_float(self):
        client = TochkaClient(sandbox=True,token=TEST_TOKEN)
        with patch.object(client,"_request",side_effect=lambda _m, _p, body: created(body)) as send:
            client.sandbox_create("synthetic-order",99901)
            method,path,body=send.call_args.args
            self.assertEqual((method,path),("POST",PAYMENTS))
            self.assertEqual(body["Data"]["amount"],"999.01")
            self.assertEqual(body["Data"]["paymentMode"],["sbp"])
            self.assertFalse(body["Data"]["preAuthorization"])
            self.assertEqual(body["Data"]["paymentLinkId"],"synthetic-order")

    def test_operation_path_injection_rejected(self):
        client=TochkaClient(sandbox=True,token=TEST_TOKEN)
        with patch("admincenter.tochka_contract.build_opener") as opener:
            for path in ("../customers", "https://evil.invalid", "id?amount=1", "id#fragment", "a/b"):
                with self.assertRaises(TochkaError):
                    client.operation(path)
            opener.assert_not_called()

    def test_redirect_rejected(self):
        with self.assertRaises(TochkaError):
            _RejectRedirect().redirect_request(None,None,302,"",{},"https://example.invalid")

    def test_get_live_fixed_host_no_write(self):
        client=TochkaClient(token="synthetic.header.signature")
        with patch("admincenter.tochka_contract.build_opener") as build:
            for path,fn in ((CUSTOMERS,client.customers),(RETAILERS,client.retailers),(PAYMENTS+"/synthetic-operation",lambda:client.operation("synthetic-operation"))):
                payload = {"Data":{"Operation":[{"operationId":"synthetic-operation","Order":[]}]}} if path.startswith(PAYMENTS+"/") else {"Data":{}}
                response_for(build,LIVE+path,payload)
                fn()
                req=build.return_value.open.call_args.args[0]
                self.assertEqual(req.full_url,LIVE+path)
                self.assertEqual(req.method,"GET")
                self.assertEqual(req.get_header("Authorization"),"Bearer synthetic.header.signature")

    def test_public_key_request_has_no_authorization(self):
        with patch("admincenter.tochka_contract.build_opener") as build:
            response_for(build,PUBLIC_KEY,self.jwk)
            self.assertEqual(fetch_public_key(),self.jwk)
            req=build.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url,PUBLIC_KEY)
            self.assertIsNone(req.get_header("Authorization"))

    def test_sandbox_isolated_http_post(self):
        client=TochkaClient(sandbox=True,token=TEST_TOKEN)
        with patch("admincenter.tochka_contract.build_opener") as build:
            payload = created({"Data": {"purpose": "CourtMonitor: тестовый заказ", "amount": "999.00",
                                       "merchantId": "200000000001097", "ttl":30, "paymentLinkId":"synthetic-order"}})
            response_for(build,SANDBOX+PAYMENTS,payload)
            self.assertEqual(client.sandbox_create("synthetic-order",99900),
                             SandboxCreated("synthetic-order","synthetic-operation",99900))
            req=build.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url,SANDBOX+PAYMENTS)
            self.assertEqual(req.method,"POST")
            self.assertEqual(req.get_header("Authorization"),"Bearer "+TEST_TOKEN)

if __name__ == "__main__":
    unittest.main()
