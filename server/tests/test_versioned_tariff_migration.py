"""Actual additive Storage migration, snapshot, fiscal and owner summary tests."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import datetime, timezone
import base64
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from cryptography.fernet import Fernet

from admincenter.accounts import Accounts, ACCOUNT_SCHEMA
from admincenter.storage import Storage, SCHEMA
from admincenter.staff import Staff, COOKIE
from admincenter.staff_pages import register_staff_pages
from flask import Flask
from admincenter.support_reports import Reports
from admincenter.fiscal_contract import ReceiptExpectation, ReceiptObservation, ReceiptPurpose, ReceiptStatus, new_payment_creation_allowed
from admincenter.fiscal_ledger import FiscalLedger, SyntheticPaymentEvidence
from admincenter.staff_mfa import totp_for
from admincenter.versioned_tariff import (SyntheticTariffSelection, publish_synthetic_version, snapshot,
                                        synthetic_versioned_enabled, amount_text, _SCHEMA)

NOW=datetime(2027,1,20,12)
LEGACY_BEFORE_CATALOG=datetime(2026,12,31,12)
FIRST=datetime(2027,1,10,12)
SECOND=datetime(2027,1,16,12)


def selection(version=2,amount=250037,tag="a"):
    return SyntheticTariffSelection(version,amount,"synthetic-policy-"+str(version),
                                    hashlib.sha256(tag.encode("ascii")).hexdigest())


class VersionedTariffMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="synthetic-tariff-migration-")
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"synthetic.sqlite"
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development",
                       "PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1",
                       "STAFF_MFA_FERNET_KEY":Fernet.generate_key().decode("ascii")},clear=True)
        env.start();self.addCleanup(env.stop)
        self.st=Storage(self.path);self.addCleanup(self.st.close_current)
        self.accounts=Accounts(self.st,clock=lambda:int(NOW.replace(tzinfo=timezone.utc).timestamp()))
        self.staff=Staff(self.accounts,Reports(self.accounts))
        self.actor=self.make_staff("owner")
        self.support=self.make_staff("support")
        self.firm=self.account("a")
        self.publish()

    def make_staff(self,role):
        email="synthetic-"+role+"@example.invalid"
        pw="synthetic-only-password"
        seed=self.staff.create_staff(email,pw,role)
        otp=totp_for(base64.b32decode(seed+"="*((-len(seed))%8)),self.staff.now()//30)
        raw,_=self.staff.login(email,pw,otp,"synthetic")
        setattr(self,role+"_cookie",raw)
        return self.staff.session(raw)

    def account(self,name):
        email="synthetic-"+name+"@example.invalid"
        with patch.object(self.accounts,"clock",return_value=int(LEGACY_BEFORE_CATALOG.replace(tzinfo=timezone.utc).timestamp())):
            _,token=self.accounts.challenge(email,"register","synthetic")
            self.accounts.complete_challenge(token,"synthetic-only-password","register","synthetic")
        return self.accounts._account(email)["firm_id"]

    def publish(self):
        for version,amount,published,effective in (
            (1,200000,"2026-12-20 00:00:00","2027-01-01 00:00:00"),
            (2,250037,"2027-01-02 00:00:00","2027-01-15 00:00:00")):
            publish_synthetic_version(self.st.conn,version=version,amount_minor=amount,
                    policy_id="synthetic-policy-"+str(version),published_at=published,effective_at=effective)

    def order(self,oid,sel=None,firm=None,when=SECOND,amount=None):
        firm=self.firm if firm is None else firm
        if amount is None:amount=amount_text(sel.amount_minor) if sel else "2000.00"
        return self.st.create_payment_order(oid,firm,"synthetic-shop",amount,30,now=when,
                    personal_limit=sel is not None,browser_single_pending=sel is not None,tariff_selection=sel)

    def observed(self,oid,*,status="succeeded",test=True,refund=None):
        order=self.st.payment_order(oid);payload={"id":"synthetic-pid-"+oid,"status":status,
            "paid":status=="succeeded","test":test,
            "metadata":{"order_id":oid,"firm_id":str(order["firm_id"])},
            "recipient":{"account_id":order["shop_id"]},"amount":{"value":order["amount"],"currency":"RUB"},
            "payment_method":{"type":"sbp"}}
        if refund:payload["refunded_amount"]={"value":refund,"currency":"RUB"}
        with patch("admincenter.storage._utcnow",return_value=NOW):
            return self.st.observe_order_payment(oid,order["shop_id"],payload)

    def receipt(self,oid,sel,status=ReceiptStatus.REGISTERED,policy=None):
        order=self.st.payment_order(oid)
        pmt=order["provider_payment_id"]
        expected=ReceiptExpectation("yookassa","synthetic-shop",oid,pmt,pmt,ReceiptPurpose.SALE,
                                    sel.amount_minor,"RUB",True,policy or sel.policy_id)
        payment=SyntheticPaymentEvidence("yookassa","synthetic-shop",oid,pmt,sel.amount_minor,
                                         "RUB","SBP",True,"succeeded",True,0)
        ledger=FiscalLedger(self.st,synthetic_storage=True);ledger.install();ledger.stage(expected)
        ledger.reconcile(ReceiptObservation(expected,status,
                                            "synthetic-receipt-"+oid if status is ReceiptStatus.REGISTERED else None))
        return ledger,expected,payment

    def test_existing_database_startup_migration_no_seed_no_row_change_restart(self):
        path=Path(self.temp.name)/"legacy.sqlite"
        # Current legacy schema unchanged from exact bc parent; construct source-shaped old DB
        # without invoking new install_schema, then actually open with Storage.
        with closing(sqlite3.connect(path)) as db:
            db.executescript(SCHEMA);db.executescript(ACCOUNT_SCHEMA)
            db.execute("INSERT INTO firms(id,name,tariff,paid_until,status,lock_mode,pay_token,created_at) VALUES(1,'synthetic','{}','2027-02-01 00:00:00','active','hard','synthetic-token','2027-01-01 00:00:00')")
            db.execute("INSERT INTO personal_accounts VALUES(1,'synthetic@example.invalid','synthetic-hash',1,1,604801)")
            db.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,created_at) VALUES('legacy-order',1,'yookassa','synthetic-shop','2000.00','RUB',30,'manual','2027-01-10 00:00:00')")
            db.commit()
            prev=[db.execute("SELECT * FROM "+t).fetchall() for t in ("firms","personal_accounts","payment_orders")]
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='tariff_price_versions'").fetchone())
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"0"}):
            self.assertFalse(synthetic_versioned_enabled())
            migrated=Storage(path)
            self.assertEqual([[tuple(r) for r in migrated.conn.execute("SELECT * FROM "+t)] for t in
                              ("firms","personal_accounts","payment_orders")],prev)
            self.assertEqual(migrated.conn.execute("SELECT COUNT(*) FROM tariff_price_versions").fetchone()[0],0)
            self.assertIsNone(snapshot(migrated.conn,"legacy-order"))
            migrated.close_current()
            reopened=Storage(path);self.addCleanup(reopened.close_current)
            self.assertEqual([[tuple(r) for r in reopened.conn.execute("SELECT * FROM "+t)] for t in
                              ("firms","personal_accounts","payment_orders")],prev)
            self.assertEqual(reopened.conn.execute("PRAGMA integrity_check").fetchone()[0],"ok")

    def test_unexpected_partial_schema_fails_closed_and_rolls_back_migration(self):
        bad=Path(self.temp.name)/"bad.sqlite"
        with closing(sqlite3.connect(bad)) as root:
            root.execute("CREATE TABLE tariff_price_versions(unexpected TEXT)")
            root.execute("INSERT INTO tariff_price_versions VALUES('synthetic-preserved')")
            root.commit()
        with self.assertRaises(RuntimeError):Storage(bad)
        with closing(sqlite3.connect(bad)) as check:
            self.assertEqual(check.execute("SELECT * FROM tariff_price_versions").fetchall(),[("synthetic-preserved",)])
            self.assertIsNone(check.execute("SELECT 1 FROM sqlite_master WHERE name='payment_order_tariff_snapshots'").fetchone())

    def test_versioned_order_atomic_snapshot_exact_retry_and_no_reprice(self):
        sel=selection(1,200000,"first")
        before=self.st.firm(self.firm)
        first=self.order("first",sel,when=FIRST)
        row=snapshot(self.st.conn,"first");self.assertEqual(row["version"],1)
        self.assertEqual((row["amount_minor"],row["policy_id"],row["consent_digest"]),
                         (200000,sel.policy_id,sel.consent_digest))
        self.assertEqual(self.order("first",sel,when=SECOND),first)
        with self.assertRaises(ValueError):self.order("first",None,when=SECOND)
        with self.assertRaises(ValueError):self.order("first",selection(),when=SECOND)
        with self.assertRaises(ValueError):self.order("stale",sel,when=SECOND)
        self.assertIsNone(self.st.payment_order("stale"))
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payment_order_tariff_snapshots").fetchone()[0],1)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
        self.assertEqual(self.st.firm(self.firm),before)

    def test_default_disabled_and_explicit_test_only_observation(self):
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"0"}):
            with self.assertRaises(ValueError):self.order("denied",selection())
            self.assertIsNone(self.st.payment_order("denied"))
        self.order("versioned",selection())
        with self.assertRaises(ValueError):self.observed("versioned",test=False)
        with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
            self.assertFalse(new_payment_creation_allowed());self.assertFalse(synthetic_versioned_enabled())
            with self.assertRaises(ValueError):self.observed("versioned")
            with self.assertRaises(ValueError):self.order("versioned",selection())
        self.assertIsNone(self.st.payment_order("versioned")["provider_payment_id"])
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)

    def test_legacy_orders_no_backfill_or_claim_new_version(self):
        legacy=self.order("legacy",None,when=LEGACY_BEFORE_CATALOG)
        self.assertIsNone(snapshot(self.st.conn,"legacy"))
        with self.assertRaises(ValueError):self.order("legacy",selection(1,200000),when=FIRST)
        self.assertEqual(self.st.payment_order("legacy"),legacy)
        self.assertIsNone(snapshot(self.st.conn,"legacy"))
        # Non-2000 legacy orders remain representable but cannot be proven as versioned.
        unknown=self.order("unknown",None,when=LEGACY_BEFORE_CATALOG,amount="999.00")
        self.assertEqual(unknown["amount"],"999.00")
        self.assertIsNone(snapshot(self.st.conn,"unknown"))
        with self.assertRaises(ValueError):self.order("new-legacy",None,when=SECOND)
        self.assertIsNone(self.st.payment_order("new-legacy"))

    def test_synthetic_versioned_full_sale_fiscal_proof_and_refund(self):
        sel=selection();self.order("versioned",sel);self.observed("versioned",status="pending")
        ledger,expected,payment=self.receipt("versioned",sel,ReceiptStatus.PENDING)
        self.assertFalse(ledger.manual_sbp_sale_proven(expected,payment))
        self.observed("versioned");self.assertFalse(ledger.manual_sbp_sale_proven(expected,payment))
        ledger.reconcile(ReceiptObservation(expected,ReceiptStatus.REGISTERED,"synthetic-receipt"))
        before=self.st.conn.total_changes
        self.assertTrue(ledger.manual_sbp_sale_proven(expected,payment));self.assertEqual(self.st.conn.total_changes,before)
        self.assertFalse(ledger.manual_sbp_sale_proven(replace(expected,policy_id="synthetic-other"),payment))
        self.assertFalse(ledger.manual_sbp_sale_proven(replace(expected,operation_id="synthetic-different"),payment))
        self.assertFalse(ledger.manual_sbp_sale_proven(expected,replace(payment,method="unknown")))
        self.observed("versioned")
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"0"}):
            self.assertFalse(ledger.manual_sbp_sale_proven(expected,payment))
        self.observed("versioned",refund="0.01")
        self.assertFalse(ledger.manual_sbp_sale_proven(expected,payment))

    def test_wrong_version_policy_receipt_cannot_be_staged(self):
        sel=selection();self.order("versioned",sel);self.observed("versioned")
        with self.assertRaises(ValueError):self.receipt("versioned",sel,policy="synthetic-other")
        ledger=FiscalLedger(self.st,synthetic_storage=True)
        self.assertIsNone(ledger.get("versioned"))

    def test_snapshot_and_order_terms_immutable_even_replace(self):
        sel=selection();self.order("versioned",sel)
        for sql in ("UPDATE tariff_price_versions SET amount_minor=1 WHERE version=2",
                    "DELETE FROM tariff_price_versions WHERE version=2",
                    "INSERT OR REPLACE INTO tariff_price_versions SELECT * FROM tariff_price_versions WHERE version=2",
                    "UPDATE payment_order_tariff_snapshots SET amount_minor=1",
                    "DELETE FROM payment_order_tariff_snapshots",
                    "INSERT OR REPLACE INTO payment_order_tariff_snapshots SELECT * FROM payment_order_tariff_snapshots",
                    "UPDATE payment_orders SET amount='1.00' WHERE order_id='versioned'",
                    "INSERT OR REPLACE INTO payment_orders SELECT * FROM payment_orders WHERE order_id='versioned'",
                    "DELETE FROM payment_orders WHERE order_id='versioned'"):
            with self.subTest(sql=sql),self.assertRaises(sqlite3.IntegrityError):
                with self.st.conn:self.st.conn.execute(sql)
        self.observed("versioned") # mutable observed/payment/credit fields are still allowed
        self.assertEqual(self.st.payment_order("versioned")["amount"],"2500.37")

    def test_duplicate_consent_and_same_order_two_threads(self):
        sel=selection();barrier=threading.Barrier(2)
        def run():
            try:
                barrier.wait(timeout=5)
                return self.order("same",sel)
            finally:self.st.close_current()
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b=[f.result(timeout=15) for f in (pool.submit(run),pool.submit(run))]
        self.assertEqual(a,b);self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payment_orders").fetchone()[0],1)
        another=self.account("duplicate")
        with self.assertRaises((ValueError,sqlite3.IntegrityError)):
            self.order("different",sel,firm=another)
        self.assertIsNone(self.st.payment_order("different"))

    def test_single_pending_preserved_and_stale_price_cannot_be_accepted(self):
        sel=selection(1,200000,"first");self.order("before",sel,when=FIRST)
        with self.assertRaises(ValueError):self.order("different",selection(),when=SECOND)
        self.assertIsNone(self.st.payment_order("different"))
        self.observed("before")
        with self.assertRaises(ValueError):self.order("stale",sel,when=SECOND)
        self.assertIsNone(self.st.payment_order("stale"))
        self.assertEqual(self.order("next",selection(),when=SECOND)["amount"],"2500.37")

    def test_mixed_owner_summary_minor_precision_legacy_unknown_pending_refund_and_scope(self):
        self.order("legacy",None,when=LEGACY_BEFORE_CATALOG);self.observed("legacy")
        for oid,sel,amount,refund,status in (
            ("new",selection(tag="new"),None,None,"succeeded"),
            ("unknown",None,"999.99",None,"succeeded"),
            ("pending",selection(tag="pending"),None,None,"pending"),
            ("refund",selection(tag="refund"),None,"0.01","succeeded"),
            ("old",selection(1,200000,"old"),None,None,"succeeded")):
            firm=self.account(oid);self.order(oid,sel,firm=firm,when=LEGACY_BEFORE_CATALOG if sel is None else FIRST if oid=="old" else SECOND,amount=amount)
            self.observed(oid,status=status)
            if refund:self.observed(oid,refund=refund)
        summary=self.staff.dashboard_summary(self.actor,"2027-01")
        self.assertEqual(summary["confirmed_unrefunded_payments"],3)
        self.assertEqual(summary["confirmed_unrefunded_minor"],650037)
        self.assertEqual(summary["confirmed_unrefunded_rub"],"6500.37")
        # Actual staff page entrypoint and real authenticated fixture cookie;
        # no listener. Exact minor amount is rendered without float rounding.
        page=Flask(__name__)
        page.config["STAFF"]=self.staff
        register_staff_pages(page)
        client=page.test_client();client.set_cookie(COOKIE,self.owner_cookie,domain="license.example.invalid")
        response=client.get("/staff?month=2027-01",base_url="https://license.example.invalid")
        self.assertEqual(response.status_code,200);self.assertIn("6 500,37 ₽",response.text)
        with self.assertRaises(PermissionError):self.staff.dashboard_summary(self.support,"2027-01")
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"0"}):
            s=self.staff.dashboard_summary(self.actor,"2027-01")
            self.assertNotIn("confirmed_unrefunded_minor",s)
            self.assertEqual((s["confirmed_unrefunded_payments"],s["confirmed_unrefunded_rub"]),(1,2000))
            response=client.get("/staff?month=2027-01",base_url="https://license.example.invalid")
            self.assertIn("2 000 ₽",response.text);self.assertNotIn("6 500,37 ₽",response.text)

    def test_snapshot_corruption_never_falls_back_to_legacy_or_fiscal_proof(self):
        sel=selection(1,200000,"old")
        self.order("versioned",sel,when=FIRST);self.observed("versioned")
        ledger,expected,payment=self.receipt("versioned",sel)
        self.assertTrue(ledger.manual_sbp_sale_proven(expected,payment))
        # Deliberately model offline corrupted fixture even after trigger loss.
        with self.st.conn:
            self.st.conn.execute("DROP TRIGGER tariff_snapshot_no_update")
            self.st.conn.execute("UPDATE payment_order_tariff_snapshots SET policy_id='corrupt'")
        self.assertFalse(ledger.manual_sbp_sale_proven(expected,payment))
        self.assertEqual(self.staff.dashboard_summary(self.actor,"2027-01")["confirmed_unrefunded_payments"],0)
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"0"}):
            self.assertEqual(self.staff.dashboard_summary(self.actor,"2027-01")["confirmed_unrefunded_rub"],0)
        with self.assertRaises(ValueError):self.order("versioned",sel,when=SECOND)

    def test_published_version_duplicate_and_retroactive_conflict(self):
        self.publish()
        with self.assertRaises(ValueError):publish_synthetic_version(self.st.conn,version=2,
                   amount_minor=1,policy_id="synthetic-policy-2",published_at="2027-01-02 00:00:00",
                   effective_at="2027-01-15 00:00:00")
        with self.assertRaises(sqlite3.IntegrityError):publish_synthetic_version(self.st.conn,version=3,
                   amount_minor=1,policy_id="synthetic-policy-3",published_at="2027-01-02 00:00:00",
                   effective_at="2027-01-12 00:00:00")
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM tariff_price_versions").fetchone()[0],2)


if __name__=="__main__":
    unittest.main()
