"""Actual signed fixture config, exact preflight/admission and strict order readback."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, rsa
from cryptography.x509.oid import NameOID

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from admincenter.tochka_internal_wiring_lab import (canonical_fixture_config, InternalFixtureBankService,
    OperationFixtureTransport, WiringDenied)
from admincenter.tochka_settlement_lab import BoundOrder,Quote
from admincenter.tochka_fiscal_wire import SyntheticReceiptLink
from admincenter.tochka_contract import TochkaClient


def fixture_ca():
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,"Synthetic CA only")])
    now=datetime.now(timezone.utc)
    cert=(x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now-timedelta(days=1))
          .not_valid_after(now+timedelta(days=1)).add_extension(x509.BasicConstraints(ca=True,path_length=None),critical=True)
          .sign(key,hashes.SHA256()))
    return cert.public_bytes(serialization.Encoding.PEM).decode()


class WiringTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key=ed25519.Ed25519PrivateKey.generate()
        cls.public=cls.key.public_key().public_bytes(serialization.Encoding.Raw,serialization.PublicFormat.Raw)
        cls.ca=fixture_ca()

    def setUp(self):
        self.env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development","PAYMENT_TOCHKA_SETTLEMENT_LAB":"1"},clear=True)
        self.env.start();self.addCleanup(self.env.stop)
        self.now=1800000001
        self.clock=patch("admincenter.tochka_internal_wiring_lab.time",side_effect=lambda:self.now)
        self.clock.start();self.addCleanup(self.clock.stop)
        self.order=BoundOrder("synthetic-order",Quote("synthetic-quote",1,2,1,200000,"synthetic-tariff",
            "2027-01-15 08:00:00",self.now+600),"synthetic-operation",self.now-1,"a"*64)
        self.fiscal=SyntheticReceiptLink("123456789","200000000000001","synthetic-order",200000,30,
            "synthetic-fiscal","usn_income","none","full_payment","service","Fixture purpose","Fixture access",
            "buyer@example.invalid")
        self.cfg={"kind":"synthetic-tochka-internal-v1","version":1,"not_before":self.now-2,
                  "expires_at":self.now+300,"customer_code":"123456789","merchant_id":"200000000000001",
                  "tax_code":"0000000000","kpp":"000000000","site":"https://courtmonitor.ru",
                  "ca_sha256":hashlib.sha256(self.ca.encode("ascii")).hexdigest(),
                  "permissions":["ReadCustomerData","ReadAcquiringData"],"receipt_policy_id":"synthetic-fiscal",
                  "tax_system":"usn_income","vat_type":"none","payment_method":"full_payment","payment_object":"service",
                  "period_days":30,"ttl_minutes":30,"purpose":"Fixture purpose","item_name":"Fixture access"}
        self.customers={"Data":{"Customer":[{"customerCode":"123456789","customerType":"Business",
                    "taxCode":"0000000000","kpp":"000000000"}]},"Links":{},"Meta":{"totalPages":1}}
        self.retailers={"Data":{"Retailer":[{"merchantId":"200000000000001","url":"https://courtmonitor.ru",
                    "status":"REG","isActive":True,"paymentModes":["sbp","card"],
                    "cashbox":"digitalKassaTochka"}]},"Links":{},"Meta":{"totalPages":1}}
        stamp=datetime.fromtimestamp(self.now,timezone.utc).isoformat()
        self.row={"customerCode":"123456789","merchantId":"200000000000001","paymentLinkId":"synthetic-order",
                  "operationId":"synthetic-operation","amount":"2000.00","status":"APPROVED","paymentType":"sbp",
                  "paymentMode":["sbp"],"preAuthorization":False,"paymentId":"synthetic-payment",
                  "transactionId":"synthetic-transaction","createdAt":stamp,"paidAt":stamp,
                  "Order":[{"orderId":"synthetic-approval","type":"approval","amount":"2000.00","time":stamp}],
                  "Client":{"email":"buyer@example.invalid"}}
        self.transport=self.make_transport()

    def make_transport(self):
        return OperationFixtureTransport(self.customers,self.retailers,{"synthetic-operation":{"Data":{"Operation":[self.row]}}})

    def start(self,config=None,**overrides):
        payload=canonical_fixture_config(self.cfg if config is None else config)
        args=dict(payload=payload,signature=self.key.sign(payload),authority_key=self.public,pinned_version=1,
                  ca_pem=self.ca,orders=((self.order,self.fiscal),),transport=self.transport,synthetic=True)
        args.update(overrides)
        return InternalFixtureBankService(**args)

    def test_exact_config_existing_guards_locked_order_and_sbp_evidence(self):
        service=self.start()
        self.assertEqual(self.transport.calls,["customers","retailers"])
        self.assertTrue(service.proof.business_confirmed)
        self.assertTrue(service.proof.retailer_confirmed)
        self.assertTrue(service.proof.fixture_policy_signed)
        self.assertFalse(service.proof.real_fiscal_policy_approved)
        self.assertFalse(service.proof.receipt_proven)
        self.assertFalse(service.proof.payment_ready)
        result=service.readback("synthetic-order")
        self.assertEqual(self.transport.calls,["customers","retailers","operation"])
        self.assertEqual(result.config_digest,service.proof.config_digest)
        self.assertEqual((result.evidence.payment_id,result.evidence.transaction_id,result.evidence.approval_id),
                         ("synthetic-payment","synthetic-transaction","synthetic-approval"))
        self.assertFalse(result.payment_ready);self.assertFalse(result.receipt_proven)
        self.assertNotIn("buyer@example.invalid",repr(result))
        self.assertFalse(hasattr(service,"create_payment"))

    def test_unsigned_wrong_authority_missing_ca_expired_policy_denied_before_transport(self):
        for overrides in ({"signature":b"x"*64},{"authority_key":b"x"*32},{"authority_key":None},
                          {"ca_pem":None},{"ca_pem":"invalid"},{"pinned_version":2},{"synthetic":False}):
            with self.subTest(keys=tuple(overrides)),self.assertRaises(WiringDenied):
                self.start(**overrides)
            self.assertEqual(self.transport.calls,[])
        for fields in ({"ca_sha256":"0"*64},{"expires_at":self.now},{"receipt_policy_id":""},
                       {"payment_method":"full_prepayment"},{"permissions":["MakeAcquiringOperation"]},
                       {"site":"https://evil.invalid"},{"merchant_id":"200000000000002"}):
            with self.subTest(fields=fields),self.assertRaises(WiringDenied):
                self.start({**self.cfg,**fields})
            self.assertEqual(self.transport.calls,[])

    def test_signed_noncanonical_duplicate_or_wrong_type_config_rejected(self):
        payload=canonical_fixture_config(self.cfg)
        for raw in (b" "+payload,
                    payload[:-1]+b',"version":1}',
                    payload[:-1]+b',"unapprovedField":"fixture"}'):
            with self.subTest(raw_length=len(raw)),self.assertRaises(WiringDenied):
                self.start(payload=raw,signature=self.key.sign(raw))
            self.assertEqual(self.transport.calls,[])
        # Python bool compares equal to integer 1; signed fiscal fields must
        # preserve the exact immutable type as well as value.
        with self.assertRaises(WiringDenied):
            self.start({**self.cfg,"ttl_minutes":True},orders=((self.order,replace(self.fiscal,ttl_minutes=1)),))
        self.assertEqual(self.transport.calls,[])

    def test_business_retailer_scope_checked_before_operation(self):
        for cfield,value in (("customerType","Personal"),("taxCode","1111111111"),("customerCode","987654321")):
            c=deepcopy(self.customers);c["Data"]["Customer"][0][cfield]=value
            transport=OperationFixtureTransport(c,self.retailers,{})
            with self.subTest(field=cfield),self.assertRaises(WiringDenied):
                self.start(transport=transport)
            self.assertNotIn("operation",transport.calls)
        for field,value in (("status","WAIT"),("isActive",False),("cashbox",{"synthetic":True}),
                            ("paymentModes",["card"]),("url","https://evil.invalid")):
            r=deepcopy(self.retailers);r["Data"]["Retailer"][0][field]=value
            transport=OperationFixtureTransport(self.customers,r,{})
            with self.subTest(field=field),self.assertRaises(WiringDenied):
                self.start(transport=transport)
            self.assertEqual(transport.calls,["customers","retailers"])
        r=deepcopy(self.retailers);r["Meta"]["totalPages"]=2
        with self.assertRaises(WiringDenied):
            self.start(transport=OperationFixtureTransport(self.customers,r,{}))

    def test_untrusted_amount_policy_reference_and_live_transport_denied(self):
        for entry in ((replace(self.order,quote=replace(self.order.quote,amount_minor=250000)),self.fiscal),
                      (self.order,replace(self.fiscal,policy_id="synthetic-wrong")),
                      (self.order,replace(self.fiscal,vat_type="vat22"))):
            with self.subTest(quote=type(entry[0])),self.assertRaises(WiringDenied):
                self.start(orders=(entry,))
            self.assertEqual(self.transport.calls,[])
        # A real network-capable transport is not an accepted service fixture.
        with self.assertRaises(WiringDenied):
            self.start(transport=TochkaClient(token="fixture.header.signature"))
        service=self.start()
        for bad in ("synthetic-operation","https://enter.tochka.com/uapi","synthetic-other",{"order":"synthetic-order"}):
            with self.subTest(ref=type(bad)),self.assertRaises(WiringDenied):
                service.readback(bad)
        self.assertEqual(self.transport.calls,["customers","retailers"])

    def test_later_expiry_and_non_sbp_or_wrong_operation_fail(self):
        service=self.start();self.now+=301
        with self.assertRaises(WiringDenied): service.readback("synthetic-order")
        self.assertEqual(self.transport.calls,["customers","retailers"])
        self.now-=301
        for changes in ({"paymentType":"card"},{"paymentMode":["sbp","card"]},{"operationId":"synthetic-other"},
                        {"amount":"2000.01"},{"receiptStatus":"registered","paymentId":None}):
            response={"Data":{"Operation":[{**self.row,**changes}]}}
            tr=OperationFixtureTransport(self.customers,self.retailers,{"synthetic-operation":response})
            with self.subTest(changes=changes),self.assertRaises(WiringDenied):
                self.start(transport=tr).readback("synthetic-order")
            self.assertEqual(tr.calls,["customers","retailers","operation"])
