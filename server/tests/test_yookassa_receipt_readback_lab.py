"""Pure wire fixture normalization and existing exact 02c fiscal integration."""
from dataclasses import replace
from datetime import datetime, timezone
import copy
import hashlib
import json
import os
import unittest
from unittest.mock import patch

from admincenter.accounts import Accounts
from admincenter.fiscal_contract import ReceiptExpectation, ReceiptPurpose, new_payment_creation_allowed
from admincenter.fiscal_ledger import FiscalLedger
from admincenter.storage import Storage
from admincenter.versioned_tariff import SyntheticTariffSelection, publish_synthetic_version
from yookassa_receipt_readback_lab import (ReadbackLabError,SyntheticPolicy,SyntheticGet,reconcile_fixture)

CREATED="2027-01-15T07:55:00Z"
CAPTURED="2027-01-15T07:56:00Z"
REGISTERED="2027-01-15T07:57:00Z"
# Fixed actual fixture clock; all times use UTC before observed readback.
AT=int(datetime(2027,1,15,8,0,tzinfo=timezone.utc).timestamp())
MID="synthetic-shop"
OID="synthetic-order"
PID="synthetic-payment"
RID="synthetic-receipt"


def body(value):
    return json.dumps(value,ensure_ascii=True,separators=(",",":")).encode("ascii")


def payment(order,expect):
    return {"id":expect.payment_id,"status":"succeeded","paid":True,"test":True,
            "amount":{"value":order["amount"],"currency":"RUB"},
            "receipt_registration":"succeeded","payment_method":{"type":"sbp","saved":False,"id":"synthetic-method"},
            "recipient":{"account_id":expect.merchant_id,"gateway_id":"synthetic-gateway"},
            "metadata":{"order_id":expect.order_id,"firm_id":str(order["firm_id"])},
            "created_at":CREATED,"captured_at":CAPTURED,"refunded_amount":{"value":"0.00","currency":"RUB"},
            "income_amount":{"value":"1980.00","currency":"RUB"}}


def receipt(order,expect):
    return {"id":RID,"type":"payment","payment_id":expect.payment_id,"status":"succeeded",
            "fiscal_document_number":"synthetic-fd","fiscal_storage_number":"synthetic-fn",
            "fiscal_attribute":"synthetic-fp","fiscal_provider_id":"synthetic-fiscal-provider",
            "registered_at":REGISTERED,"items":[{"description":"CourtMonitor synthetic 30 days","quantity":1,
            "amount":{"value":order["amount"],"currency":"RUB"},"vat_code":1,
            "payment_mode":"full_payment","payment_subject":"service"}],
            "settlements":[{"type":"cashless","amount":{"value":order["amount"],"currency":"RUB"}}]}


def inputs(order,expect):
    p=payment(order,expect);r=receipt(order,expect)
    return dict(payment_before=SyntheticGet("payment",expect.payment_id,MID,body(p),AT-20),
                receipt_list=SyntheticGet("receipt-list",expect.payment_id,MID,body({"type":"list","items":[r]}),AT-15),
                receipt_detail=SyntheticGet("receipt",RID,MID,body(r),AT-10),
                refund_list=SyntheticGet("refund-list",expect.payment_id,MID,body({"type":"list","items":[]}),AT-5),
                payment_after=SyntheticGet("payment",expect.payment_id,MID,body(p),AT))


def replace_body(g,change):
    obj=json.loads(g.body.decode("ascii"));change(obj);return replace(g,body=body(obj))


class YooKassaReadbackLabTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development",
                       "PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1"},clear=True)
        env.start();self.addCleanup(env.stop)
        self.st=Storage(":memory:");self.addCleanup(self.st.conn.close)
        self.accounts=Accounts(self.st,clock=lambda:AT)
        _,token=self.accounts.challenge("synthetic-user@example.invalid","register","synthetic")
        self.accounts.complete_challenge(token,"synthetic-only-password","register","synthetic")
        self.firm=self.accounts._account("synthetic-user@example.invalid")["firm_id"]
        self.policy=SyntheticPolicy("synthetic-policy","synthetic-gateway","CourtMonitor synthetic 30 days",1)
        self.expect=ReceiptExpectation("yookassa",MID,OID,PID,PID,ReceiptPurpose.SALE,200000,"RUB",True,self.policy.policy_id)
        self.st.create_payment_order(OID,self.firm,MID,"2000.00",30)
        self.bind_pending(OID,PID,"2000.00")
        self.order=self.st.payment_order(OID)
        self.data=inputs(self.order,self.expect)

    def bind_pending(self,oid,pid,amount):
        self.st.observe_order_payment(oid,MID,{"id":pid,"status":"pending","paid":False,
            "test":True,"metadata":{"order_id":oid,"firm_id":str(self.firm)},
            "recipient":{"account_id":MID},"amount":{"value":amount,"currency":"RUB"},
            "payment_method":{"type":"sbp","saved":False}})

    def normalize(self,**kwargs):
        data={**self.data,**kwargs}
        return reconcile_fixture(self.order,self.expect,self.policy,now=AT,synthetic=True,**data)

    def reject(self,key,change):
        with self.assertRaises(ReadbackLabError):self.normalize(**{key:replace_body(self.data[key],change)})

    def test_exact_independent_receipt_and_payment_no_live_entitlement(self):
        before=self.st.conn.total_changes
        result=self.normalize()
        self.assertEqual(self.st.conn.total_changes,before)
        self.assertFalse(result.entitlement_allowed)
        self.assertTrue(result.payment.test);self.assertEqual(result.receipt.provider_receipt_id,RID)
        self.assertEqual(result.receipt.identity,self.expect)
        ledger=FiscalLedger(self.st,synthetic_storage=True);ledger.install()
        ledger.stage(self.expect);ledger.reconcile(result.receipt)
        # Even typed normalized receipt and payment still require the actual
        # linked existing ledger credit; no independent authority here.
        self.assertFalse(ledger.manual_sbp_sale_proven(self.expect,result.payment))
        payload=payment(self.order,self.expect)
        self.st.observe_order_payment(OID,MID,payload)
        self.assertTrue(ledger.manual_sbp_sale_proven(self.expect,result.payment))
        self.st.observe_order_payment(OID,MID,payload)
        ledger.reconcile(self.normalize().receipt)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM fiscal_receipts").fetchone()[0],1)

    def test_payment_status_test_mode_method_saved_and_exact_identity(self):
        for key,value in (("id","synthetic-other"),("test",False),("test",1),("status","pending"),
                          ("status","waiting_for_capture"),("status","canceled"),("paid",False),
                          ("paid",1),("receipt_registration","pending"),("receipt_registration","canceled")):
            with self.subTest(key=key,value=value):self.reject("payment_after",lambda d:d.update({key:value}))
        for container,key,value in (("metadata","order_id","synthetic-other"),("metadata","firm_id","999"),
                  ("recipient","account_id","synthetic-other"),("recipient","gateway_id","synthetic-other"),
                  ("amount","value","1999.99"),("amount","currency","USD"),
                  ("payment_method","type","bank_card"),("payment_method","saved",True),
                  ("payment_method","saved",0),("refunded_amount","value","0.01")):
            with self.subTest(container=container,key=key):
                self.reject("payment_before",lambda d:d[container].update({key:value}))

    def test_receipt_registration_hint_alone_not_proof(self):
        self.reject("receipt_list",lambda d:d.update(items=[]))
        self.reject("receipt_detail",lambda d:d.update(status="pending"))
        self.reject("receipt_detail",lambda d:d.update(status="canceled"))
        self.reject("receipt_list",lambda d:d["items"].append(copy.deepcopy(d["items"][0])))
        self.reject("receipt_list",lambda d:d.update(next_cursor="synthetic-cursor"))

    def test_fixture_context_separation_and_exact_requested_ids(self):
        for key,change in (("receipt_detail",{"test_store":False}),
                           ("receipt_detail",{"authenticated":False}),
                           ("receipt_detail",{"merchant_id":"synthetic-other"}),
                           ("receipt_detail",{"requested_id":"synthetic-other"}),
                           ("receipt_detail",{"method":"POST"}),
                           ("receipt_detail",{"http_status":500}),
                           ("receipt_list",{"requested_id":"synthetic-other"}),
                           ("receipt_list",{"kind":"receipt"}),
                           ("payment_after",{"merchant_id":"synthetic-other"}),
                           ("refund_list",{"requested_id":"synthetic-other"})):
            with self.subTest(key=key,change=tuple(change)):
                with self.assertRaises(ReadbackLabError):self.normalize(**{key:replace(self.data[key],**change)})

    def test_cross_payment_receipt_and_distinct_list_detail_denied(self):
        for key,value in (("id","synthetic-other"),("type","refund"),("payment_id","synthetic-other"),
                          ("refund_id","synthetic-refund"),("test",False),("fiscal_provider_id","other"),
                          ("fiscal_document_number","other"),("fiscal_storage_number","other"),
                          ("fiscal_attribute","other"),("registered_at","2027-01-15T07:58:00Z")):
            with self.subTest(key=key):self.reject("receipt_detail",lambda d:d.update({key:value}))
        for key in ("fiscal_document_number","fiscal_storage_number","fiscal_attribute",
                    "fiscal_provider_id","registered_at","items","settlements"):
            with self.subTest(key=key):self.reject("receipt_detail",lambda d:d.pop(key))

    def test_receipt_items_tax_fixture_and_settlement_exact(self):
        for key,value in (("payment_mode","full_prepayment"),("payment_subject","commodity"),
                          ("quantity",2),("quantity",True),("quantity","1.000"),("vat_code",2),
                          ("description","synthetic-other")):
            with self.subTest(key=key):self.reject("receipt_detail",lambda d:d["items"][0].update({key:value}))
        self.reject("receipt_detail",lambda d:d["items"][0]["amount"].update(value="2000.01"))
        self.reject("receipt_detail",lambda d:d["items"][0]["amount"].update(currency="USD"))
        self.reject("receipt_detail",lambda d:d["settlements"][0].update(type="prepayment"))
        self.reject("receipt_detail",lambda d:d["settlements"][0]["amount"].update(value="1999.99"))
        self.reject("receipt_detail",lambda d:d["items"].append(copy.deepcopy(d["items"][0])))

    def test_independent_refund_list_and_stale_refund_deny(self):
        for status in ("pending","succeeded","canceled"):
            self.reject("refund_list",lambda d:d.update(items=[{"id":"synthetic-refund","status":status,"payment_id":PID}]))
        self.reject("refund_list",lambda d:d.update(next_cursor="synthetic-more"))
        self.reject("payment_after",lambda d:d["refunded_amount"].update(value="0.01"))
        # Documented omission of refunded_amount can be normalized only with
        # the separately complete empty refund list, not by guessing alone.
        before=replace_body(self.data["payment_before"],lambda d:d.pop("refunded_amount"))
        after=replace_body(self.data["payment_after"],lambda d:d.pop("refunded_amount"))
        self.assertEqual(self.normalize(payment_before=before,payment_after=after).payment.refunded_minor,0)

    def test_bracketed_readback_freshness_conflict_and_no_duplicate_json(self):
        with self.assertRaises(ReadbackLabError):self.normalize(payment_before=replace(self.data["payment_before"],observed_at=AT-100))
        with self.assertRaises(ReadbackLabError):self.normalize(receipt_detail=replace(self.data["receipt_detail"],observed_at=AT+1))
        with self.assertRaises(ReadbackLabError):self.normalize(payment_after=replace(self.data["payment_after"],observed_at=AT+1))
        self.reject("payment_after",lambda d:d.update(captured_at="2027-01-15T07:56:01Z"))
        bad=replace(self.data["payment_after"],body=b'{"id":"synthetic-genuine","id":"synthetic-fake"}')
        with self.assertRaises(ReadbackLabError):self.normalize(payment_after=bad)

    def test_versioned_price_policy_and_fiscal_gate_not_legacy_default(self):
        order_id,pid="synthetic-versioned-order","synthetic-versioned-payment"
        publish_synthetic_version(self.st.conn,version=1,amount_minor=250037,
            policy_id=self.policy.policy_id,published_at="2027-01-01 00:00:00",effective_at="2027-01-02 00:00:00")
        # Previous pending order must first be canceled via a local fixture observation.
        prev=payment(self.order,self.expect);prev.update(status="canceled",paid=False)
        self.st.observe_order_payment(OID,MID,prev)
        sel=SyntheticTariffSelection(1,250037,self.policy.policy_id,hashlib.sha256(b"synthetic-consent").hexdigest())
        self.st.create_payment_order(order_id,self.firm,MID,"2500.37",30,
            now=datetime(2027,1,15,7,55),personal_limit=True,browser_single_pending=True,tariff_selection=sel)
        self.bind_pending(order_id,pid,"2500.37")
        order=self.st.payment_order(order_id)
        expected=ReceiptExpectation("yookassa",MID,order_id,pid,pid,ReceiptPurpose.SALE,250037,"RUB",True,self.policy.policy_id)
        result=reconcile_fixture(order,expected,self.policy,now=AT,synthetic=True,**inputs(order,expected))
        self.st.observe_order_payment(order_id,MID,payment(order,expected))
        ledger=FiscalLedger(self.st,synthetic_storage=True);ledger.install();ledger.stage(expected);ledger.reconcile(result.receipt)
        self.assertTrue(ledger.manual_sbp_sale_proven(expected,result.payment))
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"0"}):
            self.assertFalse(ledger.manual_sbp_sale_proven(expected,result.payment))
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
            self.assertFalse(new_payment_creation_allowed())
            with self.assertRaises(ValueError):ledger.manual_sbp_sale_proven(expected,result.payment)

    def test_no_explicit_fixture_or_accepted_policy_no_evidence(self):
        with self.assertRaises(ReadbackLabError):reconcile_fixture(self.order,self.expect,self.policy,now=AT,**self.data)
        with self.assertRaises(ReadbackLabError):reconcile_fixture(self.order,replace(self.expect,policy_id="synthetic-other"),
            self.policy,now=AT,synthetic=True,**self.data)
        with self.assertRaises(ReadbackLabError):reconcile_fixture({**self.order,"save_method":1},self.expect,
            self.policy,now=AT,synthetic=True,**self.data)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)


if __name__=="__main__":
    unittest.main()
