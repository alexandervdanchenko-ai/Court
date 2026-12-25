"""Contract tests with fake merchant/IDs and generated throwaway RSA keys only."""
import base64
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import copy
import json
import os
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from admincenter.fiscal_contract import new_payment_creation_allowed
from deploy_preflight import assess, DB_PATH, KEY_PATH
from tochka_manual_sbp_lab import (LabError, SyntheticOrder, SyntheticTochkaLab,
                                   signature_hint, synthetic_creation_payload)


NOW = datetime(2026, 12, 25, 12, tzinfo=timezone.utc)
CREATED = NOW-timedelta(minutes=2)
PAID = NOW-timedelta(minutes=1)
OP1 = "00000000-0000-4000-8000-000000000001"
OP2 = "00000000-0000-4000-8000-000000000002"
TXN1 = "00000000-0000-4000-8000-000000000003"
TXN2 = "00000000-0000-4000-8000-000000000004"


def raw(obj):
    return json.dumps(obj,separators=(",",":"),ensure_ascii=True).encode("ascii")


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def jwk(key):
    pub=key.public_key().public_numbers()
    return {"kty":"RSA","n":b64(pub.n.to_bytes((pub.n.bit_length()+7)//8,"big")),
            "e":b64(pub.e.to_bytes((pub.e.bit_length()+7)//8,"big"))}


def signed(key,body,header=None):
    if header is None:header={"alg":"RS256","typ":"JWT"}
    message=(b64(raw(header))+"."+b64(body if type(body) is bytes else raw(body))).encode("ascii")
    sig=key.sign(message,padding.PKCS1v15(),hashes.SHA256())
    return message+b"."+b64(sig).encode("ascii")


def create_reply(order,op=OP1):
    return {"Data":{"status":"CREATED","customerCode":order.customer,"merchantId":order.merchant,
                    "paymentLinkId":order.link,"paymentMode":["sbp"],"preAuthorization":False,
                    "amount":"2000.00","operationId":op,"paymentLink":"https://synthetic.example.invalid"}}


def info(order,op=OP1,payment="synthetic-payment-1",txn=TXN1):
    return {"Data":{"Operation":[{"operationId":op,"paymentLinkId":order.link,
            "customerCode":order.customer,"merchantId":order.merchant,"amount":"2000.00",
            "status":"APPROVED","paymentType":"sbp","paymentMode":["sbp"],"preAuthorization":False,
            "paymentId":payment,"transactionId":txn,"createdAt":CREATED.isoformat(),
            "paidAt":PAID.isoformat(),"Order":[{"orderId":"synthetic-bank-order",
            "type":"approval","amount":"2000.00","time":PAID.isoformat()}],
            "Client":{"email":"synthetic-customer@example.invalid"},
            "Items":[{"name":"synthetic service","amount":"2000.00","quantity":1}],
            "paymentLink":"https://synthetic.example.invalid"}]},
            "Meta":{"totalPages":1}}


class TochkaManualSbpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.foreign=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.jwk=jwk(cls.key)

    def setUp(self):
        self.order=SyntheticOrder("synthetic-account-1","synthetic-link-1",CREATED)
        self.lab=SyntheticTochkaLab(synthetic=True)
        self.lab.register(self.order)
        self.lab.bind_create_response(self.order.link,raw(create_reply(self.order)))

    def observe(self,obj,op=OP1):
        observation=self.lab.observe_info(op,raw(obj),now=NOW)
        self.assertFalse(observation.receipt_proven)
        self.assertFalse(observation.entitlement_allowed)
        return observation.state

    def test_receipt_creation_contract_manual_sbp_and_no_card(self):
        d=synthetic_creation_payload(self.order,synthetic=True)["Data"]
        self.assertEqual(d["paymentMode"],["sbp"])
        self.assertIs(d["saveCard"],False);self.assertIs(d["preAuthorization"],False)
        self.assertEqual(d["amount"],"2000.00");self.assertEqual(d["paymentLinkId"],self.order.link)
        self.assertEqual(d["Client"],{"email":"synthetic-customer@example.invalid"})
        self.assertEqual(d["Items"][0]["quantity"],1)
        self.assertNotIn("consumerId",d);self.assertNotIn("card",d)
        self.assertEqual(self.order.period_days,30);self.assertEqual(self.order.trial_days,7)
        for o in (replace(self.order,amount=Decimal("1870")),replace(self.order,currency="USD"),
                  replace(self.order,period_days=31),replace(self.order,trial_days=14),
                  replace(self.order,merchant="100000000000000"),replace(self.order,account="real-account")):
            with self.assertRaises(LabError):synthetic_creation_payload(o,synthetic=True)
        with self.assertRaises(LabError):synthetic_creation_payload(self.order)
        with self.assertRaises(LabError):SyntheticTochkaLab()

    def test_bank_rs256_and_duplicate_notification_hint_without_credit(self):
        body={"synthetic":"only","iat":int(NOW.timestamp())}
        token=signed(self.key,body)
        self.assertTrue(self.lab.notification_hint(token,public_jwk=self.jwk,now=int(NOW.timestamp())))
        self.assertFalse(self.lab.notification_hint(token,public_jwk=self.jwk,now=int(NOW.timestamp())))
        # Even a valid signature containing apparent APPROVED claims yields only a digest.
        token=signed(self.key,{"status":"APPROVED","operationId":OP1,"amount":"2000.00"})
        digest=signature_hint(token,public_jwk=self.jwk,synthetic=True,now=int(NOW.timestamp()))
        self.assertRegex(digest,r"^[0-9a-f]{64}$")
        with self.assertRaises(LabError):signature_hint(token,public_jwk=self.jwk,now=int(NOW.timestamp()))

    def test_signature_confusion_invalid_key_duplicate_json_and_time(self):
        now=int(NOW.timestamp())
        malformed=[signed(self.foreign,{"synthetic":1}),
                   signed(self.key,{"synthetic":1},{"alg":"none"}),
                   signed(self.key,{"synthetic":1},{"alg":"HS256"}),
                   signed(self.key,{"synthetic":1},{"alg":"RS256","jku":"https://synthetic.example.invalid"}),
                   signed(self.key,{"synthetic":1},{"alg":"RS256","kid":"unknown"}),
                   signed(self.key,b'{"status":"CREATED","status":"APPROVED"}'),
                   signed(self.key,{"exp":now}),signed(self.key,{"nbf":now+1}),
                   signed(self.key,{"iat":now+1}),signed(self.key,{"exp":True}),
                   b"anything",b"X"*16385]
        good=signed(self.key,{"synthetic":1})
        malformed.append(good.replace(b".",b"=.",1))
        for token in malformed:
            with self.subTest(length=len(token)):
                with self.assertRaises(LabError):self.lab.notification_hint(token,public_jwk=self.jwk,now=now)
        with self.assertRaises(LabError):self.lab.notification_hint(good,public_jwk=jwk(self.foreign),now=now)

    def test_unique_order_and_idempotent_creation_binding(self):
        self.lab.register(self.order)
        self.assertEqual(self.lab.bind_create_response(self.order.link,raw(create_reply(self.order))),OP1)
        with self.assertRaises(LabError):self.lab.register(replace(self.order,account="synthetic-other-account"))
        with self.assertRaises(LabError):self.lab.bind_create_response(self.order.link,raw(create_reply(self.order,OP2)))
        another=replace(self.order,link="synthetic-link-2",account="synthetic-account-2")
        self.lab.register(another)
        with self.assertRaises(LabError):self.lab.bind_create_response(another.link,raw(create_reply(another)))
        self.assertEqual(self.lab.bind_create_response(another.link,raw(create_reply(another,OP2))),OP2)
        bad=create_reply(self.order);bad["Data"]["paymentLinkId"]="synthetic-other"
        with self.assertRaises(LabError):self.lab.bind_create_response(self.order.link,raw(bad))

    def test_approved_readback_still_awaits_settlement_and_receipt(self):
        result=info(self.order)
        self.assertEqual(self.observe(result),"approved_awaiting_settlement_and_receipt")
        self.assertEqual(self.observe(result),"approved_awaiting_settlement_and_receipt")
        # No documented receipt evidence from the acquiring info endpoint.
        result["Data"]["Operation"][0]["receipt"]={"status":"registered","id":"synthetic-untrusted"}
        self.assertEqual(self.observe(result),"approved_awaiting_settlement_and_receipt")

    def test_wrong_merchant_account_identifiers_and_exact_money_rejected(self):
        for key,value in (("merchantId","111111111111111"),("customerCode","111111111"),
                          ("operationId",OP2),("paymentLinkId","synthetic-other"),
                          ("amount","1999.99"),("amount","2000.001"),("amount",True),
                          ("amount","200000"),("currency","USD"),("paymentId",""),
                          ("transactionId","not-id"),("paymentType","card"),
                          ("paymentType","digitalRuble"),("paymentMode",["sbp","card"]),
                          ("preAuthorization",True),("CofToken",{"tokenCardId":"fake"})):
            r=info(self.order);r["Data"]["Operation"][0][key]=value
            with self.subTest(key=key):
                self.assertEqual(self.observe(r),"unavailable_or_mismatch")
        self.assertEqual(self.observe(info(self.order),OP2),"unavailable_or_mismatch")

    def test_pending_refund_and_stale_approved_after_refund_hold(self):
        for state in ("CREATED","AUTHORIZED","WAIT_FULL_PAYMENT","EXPIRED"):
            r=info(self.order);r["Data"]["Operation"][0]["status"]=state
            self.assertEqual(self.observe(r),"payment_not_confirmed")
        self.assertEqual(self.observe(info(self.order)),"approved_awaiting_settlement_and_receipt")
        r=info(self.order);r["Data"]["Operation"][0]["status"]="REFUNDED_PARTIALLY"
        self.assertEqual(self.observe(r),"refund_review_required")
        self.assertEqual(self.observe(info(self.order)),"refund_review_required")
        self.assertEqual(self.observe(r),"refund_review_required")

    def test_refund_history_even_if_status_approved_and_no_guess(self):
        r=info(self.order);r["Data"]["Operation"][0]["Order"].append(
            {"orderId":"synthetic-refund","type":"refund","amount":"1.00","time":NOW.isoformat()})
        self.assertEqual(self.observe(r),"refund_review_required")
        self.assertEqual(self.observe(info(self.order)),"refund_review_required")

    def test_missing_ambiguous_malformed_or_future_readback_denied(self):
        for key in ("paidAt","createdAt","Order","paymentId","transactionId","paymentMode","paymentLinkId"):
            r=info(self.order);del r["Data"]["Operation"][0][key]
            self.assertEqual(self.observe(r),"unavailable_or_mismatch")
        for tweak in ("duplicate", "pages","boolean_pages","order_amount","old","future"):
            r=info(self.order);data=r["Data"]["Operation"][0]
            if tweak=="duplicate":r["Data"]["Operation"].append(copy.deepcopy(data))
            if tweak=="pages":r["Meta"]["totalPages"]=2
            if tweak=="boolean_pages":r["Meta"]["totalPages"]=True
            if tweak=="order_amount":data["Order"][0]["amount"]="1999.99"
            if tweak=="old":data["createdAt"]=(CREATED-timedelta(days=1)).isoformat()
            if tweak=="future":data["paidAt"]=(NOW+timedelta(days=1)).isoformat()
            self.assertEqual(self.observe(r),"unavailable_or_mismatch")
        self.assertEqual(self.lab.observe_info(OP1,b'{"Data":{},"Data":{}}',now=NOW).state,"unavailable_or_mismatch")

    def test_cross_order_payment_and_transaction_cannot_be_borrowed(self):
        self.assertEqual(self.observe(info(self.order)),"approved_awaiting_settlement_and_receipt")
        another=replace(self.order,link="synthetic-link-2",account="synthetic-account-2")
        self.lab.register(another);self.lab.bind_create_response(another.link,raw(create_reply(another,OP2)))
        self.assertEqual(self.observe(info(another,OP2,txn=TXN2),OP2),"unavailable_or_mismatch")
        self.assertEqual(self.observe(info(another,OP2,payment="synthetic-payment-2"),OP2),"unavailable_or_mismatch")
        self.assertEqual(self.observe(info(another,OP2,payment="synthetic-payment-2",txn=TXN2),OP2),
                         "approved_awaiting_settlement_and_receipt")
        self.assertEqual(self.observe(info(self.order,payment="synthetic-payment-alt")),"unavailable_or_mismatch")

    def test_production_fiscal_and_licensing_preflight_remain_blocked(self):
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"},clear=True):
            self.assertFalse(new_payment_creation_allowed())
        env={"COURTMON_VPS_DEPLOYMENT_STAGE":"licensing-pilot","COURTMON_LICENSE_MODE":"production",
             "ADMINCENTER_DB":DB_PATH,"LICENSE_PRIVATE_KEY":KEY_PATH,
             "PUBLIC_BASE_URL":"https://license.synthetic-courtmonitor.ru",
             "PAYMENT_TOCHKA_TOKEN":"synthetic-not-allowed"}
        def no_probe(*args):raise AssertionError("no metadata probe after forbidden payment config")
        self.assertIn("PAYMENT_CREDENTIALS_FORBIDDEN",assess(env,platform="linux",uid=1000,service_user="courtlic",probe=no_probe).errors)


if __name__=="__main__":
    unittest.main()
