"""Test exact b1ca13c Quote/BoundOrder with strict offline adapter."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import patch
import os
import test_tochka_settlement_lab as settlement
from admincenter.tochka_contract import _project_info, TochkaError
from admincenter.tochka_fiscal_wire import build_receipt_link, FiscalWireError
from admincenter.tochka_wire_settlement_rehearsal import WireSettlementRehearsal
from admincenter.tochka_settlement_lab import FiscalReadback
from admincenter.tochka_order_evidence import (financial_evidence, fixture_echo_evidence,
    IndependentFixtureReceipt, match_fixture_receipt)


class OrderEvidenceTests(TestCase):
    def setUp(self):
        self.fixture = settlement.SettlementTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        f = self.fixture
        oid, op = f.stage()
        self.order = f.lab._orders[oid]
        bridge = WireSettlementRehearsal(f.lab)
        body = bridge.link(f.token, oid)
        self.fiscal = bridge.expected[op]
        t = datetime.fromtimestamp(f.now, timezone.utc).isoformat()
        row = deepcopy(body["Data"])
        row.update(operationId=op,status="APPROVED",paymentType="sbp",paymentId="synthetic-payment",
                   transactionId="synthetic-transaction",createdAt=t,paidAt=t,
                   Order=[{"orderId":"synthetic-approval","type":"approval","amount":"2000.00","time":t}])
        self.response = {"Data":{"Operation":[row]}}
        self.row = row

    def evidence(self):
        return financial_evidence(self.order,self.fiscal,self.response,synthetic=True)

    def proof(self):
        e=self.evidence()
        return IndependentFixtureReceipt(FiscalReadback(self.order.order_id,self.order.operation_id,
            e.payment_id,200000,"synthetic-fiscal-receipt"),e.receipt_binding)

    def unchanged(self):
        self.fixture.unchanged(self.order.order_id)

    def test_exact_quote_provider_identity_echo_and_independent_receipt(self):
        e = self.evidence()
        projected = _project_info(self.response,self.order.operation_id)
        self.assertNotIn("Client",projected["Data"]["Operation"][0])
        self.assertNotIn("Items",projected["Data"]["Operation"][0])
        self.assertEqual(e,financial_evidence(self.order,self.fiscal,projected,synthetic=True))
        self.assertEqual(e,fixture_echo_evidence(self.order,self.fiscal,self.response,synthetic=True))
        self.assertEqual((e.payment_id,e.transaction_id,e.approval_id),
                         ("synthetic-payment","synthetic-transaction","synthetic-approval"))
        self.assertEqual(e.receipt_status,"unknown")
        self.assertNotIn("example.invalid",repr(e))
        self.assertEqual(match_fixture_receipt(self.order,self.fiscal,projected,self.proof(),synthetic=True),
                         "synthetic_order_receipt_matches_no_credit")
        self.unchanged()

    def test_transport_projection_never_claims_fiscal_echo(self):
        projected=_project_info(self.response,self.order.operation_id)
        with self.assertRaises(FiscalWireError):
            fixture_echo_evidence(self.order,self.fiscal,projected,synthetic=True)
        self.row["Items"][0]["vatType"]="vat22"
        with self.assertRaises(FiscalWireError):
            fixture_echo_evidence(self.order,self.fiscal,self.response,synthetic=True)
        self.assertEqual(self.evidence().receipt_status,"unknown")
        self.unchanged()

    def test_immutable_price_and_quote_consent_digest(self):
        proof=self.proof()
        f=self.fixture
        f.now+=1
        f.publish(2,250037,0)
        self.assertEqual(match_fixture_receipt(self.order,self.fiscal,self.response,proof,synthetic=True),
                         "synthetic_order_receipt_matches_no_credit")
        for changed in (replace(self.order.quote,amount_minor=250037),replace(self.order.quote,version=2),
                        replace(self.order.quote,account_id=self.order.quote.account_id+1),
                        replace(self.order.quote,policy_id="synthetic-other")):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                match_fixture_receipt(replace(self.order,quote=changed),self.fiscal,self.response,proof,synthetic=True)
        with self.assertRaises(ValueError):
            match_fixture_receipt(replace(self.order,consent_digest="f"*64),self.fiscal,self.response,proof,synthetic=True)
        with self.assertRaises(ValueError):
            match_fixture_receipt(self.order,replace(self.fiscal,policy_id="synthetic-fiscal-other"),self.response,proof,synthetic=True)
        self.unchanged()

    def test_provider_fields_and_distinct_identities_fail_closed(self):
        for changes in ({"merchantId":"123456789012345"},{"paymentLinkId":"synthetic-other"},
                        {"operationId":"synthetic-other"},{"currency":"USD"},{"preAuthorization":None},
                        {"paymentId":"synthetic-transaction"},{"paymentId":None},
                        {"paymentType":"card"},{"paymentMode":["sbp","card"]},{"amount":"2000.01"},
                        {"createdAt":"2020-01-01T00:00:00Z"},
                        {"Order":self.row["Order"]+[{"orderId":"synthetic-refund","type":"refund",
                                                   "amount":"0.01","time":self.row["paidAt"]}]}):
            row={**self.row,**changes}
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                financial_evidence(self.order,self.fiscal,{"Data":{"Operation":[row]}},synthetic=True)
        self.unchanged()

    def test_no_bank_response_can_be_own_fiscal_proof(self):
        p=self.proof()
        self.row.update(receiptStatus="registered",receiptId="synthetic-fake-receipt")
        self.assertEqual(self.evidence().receipt_status,"unknown")
        for proof in (None,self.row,replace(p,evidence_binding="0"*64),
                      replace(p,observation=replace(p.observation,payment_id="synthetic-transaction")),
                      replace(p,observation=replace(p.observation,receipt_id="synthetic-payment")),
                      replace(p,observation=replace(p.observation,source="webhook")),
                      replace(p,observation=replace(p.observation,status="pending"))):
            with self.subTest(kind=type(proof)),self.assertRaises(ValueError):
                match_fixture_receipt(self.order,self.fiscal,self.response,proof,synthetic=True)
        self.unchanged()

    def test_production_and_nonfixture_denied(self):
        with self.assertRaises(ValueError):
            financial_evidence(self.order,self.fiscal,self.response)
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
            with self.assertRaises(ValueError):
                self.evidence()
        with self.assertRaises(ValueError):
            financial_evidence(self.order,replace(self.fiscal,customer_code="987654321"),
                               self.response,synthetic=True)
        self.unchanged()
