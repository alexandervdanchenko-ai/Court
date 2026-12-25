"""Real canonical SQLite + Accounts.session; strictly synthetic memory only."""
import os
import unittest
from unittest.mock import patch
from dataclasses import replace
from datetime import datetime, timezone, timedelta
from admincenter.accounts import Accounts, ACCOUNT_SCHEMA, _token
from admincenter.storage import Storage
from admincenter.versioned_tariff import publish_synthetic_version
from admincenter.tochka_settlement_lab import (
    TochkaSettlementLab, MockBank, BankReadback, FiscalReadback,
)


class SettlementTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"COURTMON_LICENSE_MODE":"development",
            "PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1", "PAYMENT_TOCHKA_SETTLEMENT_LAB":"1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.now = 1800000000
        self.st = Storage(":memory:")
        self.addCleanup(self.st.conn.close)
        self.st.conn.executescript(ACCOUNT_SCHEMA)
        self.ac = Accounts.__new__(Accounts)
        self.ac.st = self.st
        self.ac.clock = lambda: self.now
        self.token, self.firm = self.account("a")
        self.other, self.other_firm = self.account("b")
        self.bank = MockBank()
        self.lab = TochkaSettlementLab(self.ac, self.bank)
        self.publish(1, 200000, -10)
        # Actual ledger prior order. Use fixed server UTC for reproducible paid_until.
        self.clockpatch = patch("admincenter.storage._utcnow", side_effect=lambda:
            datetime.fromtimestamp(self.now, timezone.utc).replace(tzinfo=None))
        self.clockpatch.start()
        self.addCleanup(self.clockpatch.stop)
        self.prior = self.st.record_payment(self.firm, "synthetic-legacy", "past", "1800.00", 30)

    def account(self, name):
        token = name * 43
        f = self.st.create_firm("fixture", days=0)
        c = self.st.conn
        a = c.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) "
                      "VALUES(?,?,?,?,?)", (name+"@example.invalid","fixture-only",f,self.now,self.now+7*86400)).lastrowid
        c.execute("INSERT INTO account_sessions(token_hash,account_id,kind,expires_at) VALUES(?,?,'web',?)",
                  (_token(token),a,self.now+3600))
        c.commit()
        return token, f

    def publish(self, version, minor, offset):
        when = datetime.fromtimestamp(self.now+offset,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        publish_synthetic_version(self.st.conn,version=version,amount_minor=minor,
                  policy_id=f"synthetic-v{version}",published_at=when,effective_at=when)

    def stage(self, token=None):
        token = token or self.token
        q = self.lab.quote(token)
        oid = self.lab.accept(token,q,confirmed=True)
        self.assertEqual(self.lab.accept(token,q,confirmed=True),oid)
        return oid, self.lab._orders[oid].operation_id

    def proof(self, oid, op, **changes):
        p = BankReadback(oid,op,"synthetic-payment-one",200000,self.now,"approved",True)
        p = replace(p,**changes)
        self.bank.operations[op] = p
        return p

    def fiscal(self, p, **changes):
        r = FiscalReadback(p.order_id,p.operation_id,p.payment_id,p.amount_minor,"synthetic-receipt-one")
        self.bank.receipts[p.operation_id] = replace(r,**changes)

    def unchanged(self, oid):
        self.assertIsNone(self.st.payment_order(oid)["credited_until"])
        self.assertEqual(self.st.firm(self.firm)["paid_until"],self.prior)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)

    def test_exact_credit_and_replay_old_price(self):
        oid,op = self.stage()
        self.now += 1
        self.publish(2,250037,0)
        p=self.proof(oid,op);self.fiscal(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")
        paid=self.st.firm(self.firm)["paid_until"]
        self.assertEqual(paid,(datetime.strptime(self.prior,"%Y-%m-%d %H:%M:%S")+timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"))
        self.assertEqual(self.lab.reconcile(self.token,oid),"already-credited")
        self.assertEqual(self.st.firm(self.firm)["paid_until"],paid)
        rows=self.st.conn.execute("SELECT amount FROM payments ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in rows],["1800.00","2000.00"])
        self.assertEqual(self.st.payment_order(oid)["credited_until"],paid)

    def test_pending_and_no_receipt_fail_closed(self):
        oid,op=self.stage()
        self.assertEqual(self.lab.reconcile(self.token,oid),"pending");self.unchanged(oid)
        self.proof(oid,op,status="pending",paid=False)
        self.assertEqual(self.lab.reconcile(self.token,oid),"pending");self.unchanged(oid)
        self.now+=1
        p=self.proof(oid,op)
        self.assertEqual(self.lab.reconcile(self.token,oid),"awaiting-fiscal");self.unchanged(oid)
        self.fiscal(p,status="pending")
        self.assertEqual(self.lab.reconcile(self.token,oid),"awaiting-fiscal");self.unchanged(oid)
        self.fiscal(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")

    def test_fiscal_mismatch(self):
        oid,op=self.stage();p=self.proof(oid,op)
        for k,v in (("order_id","synthetic-other"),("operation_id","synthetic-other"),
                    ("payment_id","synthetic-other"),("amount_minor",200001),("currency","USD"),
                    ("status","failed"),("source","webhook"),("receipt_id","bad")):
            with self.subTest(field=k):
                self.fiscal(p,**{k:v})
                self.assertEqual(self.lab.reconcile(self.token,oid),"awaiting-fiscal")
                self.unchanged(oid)

    def test_untrusted_or_wrong_bank_facts(self):
        oid,op=self.stage()
        for k,v in (("order_id","synthetic-other"),("operation_id","synthetic-other"),
                    ("customer","synthetic-other"),("merchant","synthetic-other"),("amount_minor",200001),
                    ("currency","USD"),("method","card"),("source","webhook"),
                    ("paid",False),("observed_at",self.now-1),("payment_id",op)):
            with self.subTest(field=k):
                p=self.proof(oid,op,**{k:v});self.fiscal(p)
                with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
                self.unchanged(oid)
        self.bank.operations[op]={"screenshot":True,"paid":True}
        with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
        self.unchanged(oid)

    def test_wrong_owner_and_revoked_token(self):
        oid,op=self.stage();p=self.proof(oid,op);self.fiscal(p)
        for token in (self.other,"invalid"):
            with self.assertRaises(ValueError):self.lab.reconcile(token,oid)
        self.st.conn.execute("UPDATE account_sessions SET revoked_at=? WHERE token_hash=?",(self.now,_token(self.token)))
        self.st.conn.commit()
        with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
        self.unchanged(oid)

    def test_canceled_then_approved_contradiction(self):
        oid,op=self.stage();self.proof(oid,op,status="canceled",paid=False)
        self.assertEqual(self.lab.reconcile(self.token,oid),"canceled")
        self.now+=1;p=self.proof(oid,op);self.fiscal(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"review")
        self.assertTrue(self.st.payment_review_pending(self.firm));self.unchanged(oid)

    def test_refund_before_credit(self):
        oid,op=self.stage();p=self.proof(oid,op,refunded_minor=1000);self.fiscal(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"review");self.unchanged(oid)
        self.now+=1;p=self.proof(oid,op);self.fiscal(p)
        with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
        self.unchanged(oid)

    def test_postcredit_refund_review_no_time_guess(self):
        oid,op=self.stage();p=self.proof(oid,op);self.fiscal(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")
        paid=self.st.firm(self.firm)["paid_until"]
        self.now+=1;p=self.proof(oid,op,refunded_minor=100)
        self.assertEqual(self.lab.reconcile(self.token,oid),"review")
        self.assertEqual(self.st.firm(self.firm)["paid_until"],paid)
        self.assertTrue(self.st.payment_review_pending(self.firm))
        self.assertEqual(self.lab.reconcile(self.token,oid),"review")
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],2)

    def test_dispute_no_credit(self):
        oid,op=self.stage();p=self.proof(oid,op,disputed=True);self.fiscal(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"review");self.unchanged(oid)

    def test_atomic_failure_rolls_back_credit_and_observation(self):
        oid,op=self.stage();p=self.proof(oid,op);self.fiscal(p)
        original=self.st._record_payment_locked
        def fail(*args):
            original(*args)
            raise RuntimeError("fixture failure after ledger write")
        with patch.object(self.st,"_record_payment_locked",side_effect=fail), self.assertRaises(RuntimeError):
            self.lab.reconcile(self.token,oid)
        self.unchanged(oid)
        self.assertIsNone(self.st.payment_order(oid)["provider_payment_id"])
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM synthetic_tochka_lab_receipts").fetchone()[0],0)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")

    def test_duplicate_payment_across_orders(self):
        oid,op=self.stage();p=self.proof(oid,op);self.fiscal(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")
        oid2,op2=self.stage(self.other);p2=self.proof(oid2,op2);self.fiscal(p2,receipt_id="synthetic-receipt-two")
        before=self.st.firm(self.other_firm)["paid_until"]
        with self.assertRaises(ValueError):self.lab.reconcile(self.other,oid2)
        self.assertEqual(self.st.firm(self.other_firm)["paid_until"],before)
        self.assertIsNone(self.st.payment_order(oid2)["credited_until"])

    def test_duplicate_fiscal_receipt_across_orders(self):
        oid,op=self.stage();p=self.proof(oid,op);self.fiscal(p)
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")
        oid2,op2=self.stage(self.other)
        p2=self.proof(oid2,op2,payment_id="synthetic-payment-two");self.fiscal(p2)
        with self.assertRaises(ValueError):self.lab.reconcile(self.other,oid2)
        self.assertIsNone(self.st.payment_order(oid2)["credited_until"])
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM synthetic_tochka_lab_receipts").fetchone()[0],1)

    def test_stale_quote_and_wrong_echo(self):
        q=self.lab.quote(self.token)
        with self.assertRaises(ValueError):self.lab.accept(self.token,{**q,"amount_minor":200001},confirmed=True)
        with self.assertRaises(ValueError):self.lab.accept(self.token,q,confirmed=1)
        self.now+=1;self.publish(2,250037,0)
        with self.assertRaises(ValueError):self.lab.accept(self.token,q,confirmed=True)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],0)

    def test_extra_attached_database_rejected(self):
        self.st.conn.execute("ATTACH DATABASE ':memory:' AS other")
        try:
            with self.assertRaises(ValueError):self.lab.quote(self.token)
        finally:
            self.st.conn.execute("DETACH DATABASE other")

    def test_flag_disabled(self):
        oid,op=self.stage();p=self.proof(oid,op);self.fiscal(p)
        with patch.dict(os.environ,{"PAYMENT_TOCHKA_SETTLEMENT_LAB":"0"}):
            with self.assertRaises(ValueError):self.lab.reconcile(self.token,oid)
        self.unchanged(oid)


if __name__ == "__main__":
    unittest.main()
