"""Cross-module tests of offline wire→settlement; receipt proof independent."""
import copy
from datetime import datetime, timezone, timedelta
from dataclasses import replace
from admincenter.tochka_wire_settlement_rehearsal import WireSettlementRehearsal
from admincenter.tochka_settlement_lab import FiscalReadback
from admincenter.tochka_fiscal_wire import FiscalWireError
from test_tochka_settlement_lab import SettlementTests

class WireIntegrationTests(SettlementTests):
    def stage_wire(self, token=None):
        token = token or self.token
        oid, op = self.stage(token)
        self.bridge = getattr(self, "bridge", WireSettlementRehearsal(self.lab))
        body = self.bridge.link(token, oid)
        self.assertEqual(body["Data"]["paymentLinkId"], oid)
        self.assertEqual(body["Data"]["amount"], "2000.00")
        self.assertIs(body["Data"]["saveCard"], False)
        self.assertEqual(body["Data"]["paymentMode"], ["sbp"])
        self.assertEqual(self.st.payment_order(oid)["mode"], "manual")
        self.assertEqual(self.st.payment_order(oid)["save_method"], 0)
        return oid, op, body

    def raw(self, op, body, transaction="synthetic-txn", approval="synthetic-approval", refund=None):
        row = copy.deepcopy(body["Data"])
        row.update(operationId=op, status="APPROVED", paymentType="sbp", transactionId=transaction)
        t = datetime.fromtimestamp(self.now, timezone.utc).isoformat()
        row["Order"] = [{"orderId":approval,"type":"approval","amount":"2000.00","time":t}]
        if refund:
            row["Order"].append({"orderId":"synthetic-refund","type":"refund","amount":refund,"time":t})
            row["status"] = "REFUNDED_PARTIALLY"
        response = {"Data":{"Operation":[row]}}
        self.bridge.raw[op] = (self.now,response)
        return row

    def receipt(self, oid, op, transaction="synthetic-txn", receipt="synthetic-receipt"):
        self.bank.receipts[op] = FiscalReadback(oid,op,transaction,200000,receipt)

    def test_wire_credit_requires_independent_receipt_and_keeps_old_price(self):
        oid,op,body=self.stage_wire()
        self.now+=1;self.publish(2,250037,0)
        row=self.raw(op,body)
        row.update(receiptStatus="registered",receiptId="synthetic-forged")
        self.assertEqual(self.bridge.reconcile(self.token,oid),"awaiting-fiscal")
        self.unchanged(oid)
        self.receipt(oid,op)
        self.assertEqual(self.bridge.reconcile(self.token,oid),"credited")
        paid=self.st.firm(self.firm)["paid_until"]
        self.assertEqual(paid,(datetime.strptime(self.prior,"%Y-%m-%d %H:%M:%S")+timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual(self.bridge.reconcile(self.token,oid),"already-credited")
        self.assertEqual(self.st.firm(self.firm)["paid_until"],paid)
        self.assertEqual([r[0] for r in self.st.conn.execute("SELECT amount FROM payments ORDER BY id")],["1800.00","2000.00"])

    def test_wire_invalid_response_clears_previous_normalization(self):
        oid,op,body=self.stage_wire()
        row=self.raw(op,body)
        self.assertEqual(self.bridge.reconcile(self.token,oid),"awaiting-fiscal")
        self.receipt(oid,op)
        row["amount"]="2000.01"
        with self.assertRaises(FiscalWireError):self.bridge.reconcile(self.token,oid)
        self.assertEqual(self.lab.reconcile(self.token,oid),"pending")
        self.unchanged(oid)

    def test_wire_wrong_session_and_postcredit_refund(self):
        oid,op,body=self.stage_wire();self.raw(op,body);self.receipt(oid,op)
        with self.assertRaises(ValueError):self.bridge.reconcile(self.other,oid)
        with self.assertRaises(ValueError):self.bridge.link(self.other,oid)
        self.assertEqual(self.bridge.reconcile(self.token,oid),"credited")
        paid=self.st.firm(self.firm)["paid_until"]
        self.now+=1;self.raw(op,body,refund="10.00")
        self.assertEqual(self.bridge.reconcile(self.token,oid),"review")
        self.assertEqual(self.st.firm(self.firm)["paid_until"],paid)

    def test_wire_duplicate_approval_and_transaction(self):
        oid,op,body=self.stage_wire();self.raw(op,body);self.receipt(oid,op)
        self.assertEqual(self.bridge.reconcile(self.token,oid),"credited")
        other,other_op,other_body=self.stage_wire(self.other)
        self.raw(other_op,other_body,transaction="synthetic-other-txn")
        self.receipt(other,other_op,transaction="synthetic-other-txn",receipt="synthetic-other-receipt")
        with self.assertRaises(ValueError):self.bridge.reconcile(self.other,other)
        self.raw(other_op,other_body,approval="synthetic-other-approval")
        self.receipt(other,other_op,receipt="synthetic-other-receipt")
        with self.assertRaises(ValueError):self.bridge.reconcile(self.other,other)
        self.assertIsNone(self.st.payment_order(other)["credited_until"])

    def test_wire_no_journal_no_credit(self):
        oid,op,body=self.stage_wire();row=self.raw(op,body);self.receipt(oid,op)
        row["status"]="CREATED";row.pop("paymentType");row.pop("transactionId");row["Order"]=[]
        self.assertEqual(self.bridge.reconcile(self.token,oid),"pending")
        self.unchanged(oid)

    def test_wire_same_order_approval_cannot_change(self):
        oid,op,body=self.stage_wire();self.raw(op,body)
        self.assertEqual(self.bridge.reconcile(self.token,oid),"awaiting-fiscal")
        self.receipt(oid,op)
        self.now+=1;self.raw(op,body,approval="synthetic-new-approval")
        with self.assertRaises(ValueError):self.bridge.reconcile(self.token,oid)
        self.unchanged(oid)
