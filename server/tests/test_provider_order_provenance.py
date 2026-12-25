import os
from pathlib import Path
import tempfile
import threading
import unittest
from dataclasses import replace
from unittest.mock import patch
from admincenter.accounts import Accounts
from admincenter.storage import Storage
from admincenter.provider_order_provenance import ProviderJournal,SyntheticOrder,SyntheticReadback,is_bound
from admincenter.versioned_tariff import SyntheticTariffSelection,publish_synthetic_version,snapshot as tariff_snapshot
import sqlite3

T0="2027-01-15 10:00:00"
T1="2027-01-15 10:01:00"
T2="2027-01-15 10:02:00"
T3="2027-01-15 10:03:00"
T4="2027-01-15 10:04:00"


class JournalTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development","PAYMENT_PROVIDER_PROVENANCE_SYNTHETIC":"0","PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1"},clear=True)
        env.start();self.addCleanup(env.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"fixture.db"
        # Create actual previous schema with no provenance table, then open
        # through actual Storage startup migration.
        self.st=Storage(self.path)
        ac=Accounts(self.st)
        _,token=ac.challenge("fixture@example.invalid","register","synthetic")
        ac.complete_challenge(token,"synthetic-only-password","register","synthetic")
        self.firm=ac._account("fixture@example.invalid")["firm_id"]
        self.paid=self.st.firm(self.firm)["paid_until"]
        self.st.create_payment_order("historic",self.firm,"historic-shop","2000.00",30)
        self.st.observe_order_payment("historic","historic-shop",{
            "id":"historic-payment","status":"canceled","paid":False,
            "metadata":{"order_id":"historic","firm_id":str(self.firm)},
            "recipient":{"account_id":"historic-shop"},"amount":{"value":"2000.00","currency":"RUB"},
            "payment_method":{"type":"sbp","saved":False}})
        self.old=self.st.payment_order("historic")
        self.assertFalse(is_bound(self.st.conn,"historic"))
        self.assertFalse(self.st.conn.execute("SELECT 1 FROM sqlite_master WHERE name='synthetic_provider_orders'").fetchone())
        self.st.close_current()
        os.environ["PAYMENT_PROVIDER_PROVENANCE_SYNTHETIC"]="1"
        self.reopen()
        self.j=ProviderJournal(self.st)
        self.y=SyntheticOrder("synthetic-y-order","synthetic-intent",self.firm,"yookassa","synthetic-y-shop",200000,"synthetic-legacy-fixed","synthetic-y-consent")
        self.t=replace(self.y,order_id="synthetic-t-order",provider="tochka",merchant="synthetic-t-shop",predecessor=self.y.order_id,consent_id="synthetic-t-consent")

    def reopen(self):
        self.st=Storage(self.path)
        self.addCleanup(self.st.close_current)

    def tearDown(self):
        self.assertEqual(self.st.firm(self.firm)["paid_until"],self.paid)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
        self.assertEqual(self.st.payment_order("historic"),self.old)

    def create(self,s=None,at=T0):
        return self.j.create(s or self.y,accepted_at=at,confirmed=True)

    def obs(self,s, state="pending",at=T1,**kw):
        base=dict(order=s,event_id="synthetic-event-"+state,
                  payment_id="synthetic-payment",operation_id="synthetic-payment" if s.provider=="yookassa" else "synthetic-operation-t",
                  state=state,paid=state=="succeeded",final_get=True,observed_at=at)
        return SyntheticReadback(**{**base,**kw})

    def switch(self):
        self.create()
        self.assertEqual(self.j.observe(self.obs(self.y,"canceled")),"canceled")
        self.assertEqual(self.create(self.t,T2),"created")

    def test_existing_database_migration_and_restart_no_backfill(self):
        self.assertEqual(self.st.payment_order("historic"),self.old)
        self.assertFalse(is_bound(self.st.conn,"historic"))
        self.switch()
        self.st.close_current();self.reopen();self.j=ProviderJournal(self.st)
        self.assertTrue(is_bound(self.st.conn,self.y.order_id))
        self.assertEqual(self.create(self.t,T2),"same-order")
        self.assertEqual(self.st.payment_order(self.t.order_id)["provider"],"tochka")
        self.assertEqual(self.st.payment_order(self.y.order_id)["shop_id"],"synthetic-y-shop")
        self.assertIsNone(self.st.payment_order(self.t.order_id)["provider_payment_id"])

    def test_unknown_pending_and_expiry_do_not_switch(self):
        self.create()
        with self.assertRaises(ValueError):self.create(self.t,T2)
        with self.assertRaises(ValueError):self.j.observe(self.obs(self.y,"canceled",final_get=False))
        with self.assertRaises(ValueError):self.create(self.t,T2)
        self.j.observe(self.obs(self.y,"canceled"))
        with self.assertRaises(ValueError):self.create(self.t,T0)
        self.assertEqual(self.create(self.t,T2),"created")
        with self.assertRaises(ValueError):self.create(replace(self.t,order_id="synthetic-another",consent_id="synthetic-third"),T3)

    def test_original_order_immutable_and_default_retry_denied(self):
        self.create()
        with self.assertRaises(ValueError):self.create(replace(self.y,merchant="synthetic-other"))
        with self.assertRaises(ValueError):self.st.create_payment_order(self.y.order_id,self.firm,self.y.merchant,"2000.00",30)
        with self.assertRaises(ValueError):self.st.apply_order_payment(self.y.order_id,self.y.merchant,{},credit=True)
        with self.assertRaises(ValueError):self.st.create_payment_order("new-legacy",self.firm,self.y.merchant,"2000.00",30)
        for sql in ("UPDATE payment_orders SET provider='tochka' WHERE order_id=?",
                    "UPDATE payment_orders SET provider_status='canceled' WHERE order_id=?",
                    "DELETE FROM payment_orders WHERE order_id=?",
                    "INSERT OR REPLACE INTO payment_orders SELECT * FROM payment_orders WHERE order_id=?",
                    "UPDATE synthetic_provider_orders SET merchant='other' WHERE order_id=?",
                    "DELETE FROM synthetic_provider_orders WHERE order_id=?"):
            with self.subTest(sql=sql),self.assertRaises(sqlite3.IntegrityError):
                self.st.conn.execute(sql,(self.y.order_id,))
            self.st.conn.rollback()

    def test_namespaced_id_and_replay_conflict(self):
        self.switch()
        self.j.observe(self.obs(self.t,at=T3,event_id="synthetic-t-pend"))
        with self.assertRaises(ValueError):self.j.observe(self.obs(self.t,at=T4,operation_id="synthetic-payment",event_id="synthetic-t-bad"))
        good=self.obs(self.t,"succeeded",T4,event_id="synthetic-t-paid")
        self.assertEqual(self.j.observe(good),"paid-unverified")
        self.assertEqual(self.j.observe(good),"paid-unverified")
        with self.assertRaises(ValueError):self.j.observe(replace(good,refunded_minor=1))
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM synthetic_provider_identity").fetchone()[0],2)

    def test_return_to_original_provider_never_reuses_old_payment(self):
        self.switch()
        self.j.observe(self.obs(self.t,"canceled",T3,event_id="synthetic-t-cancel"))
        y2=replace(self.y,order_id="synthetic-y2",consent_id="synthetic-y2-consent",predecessor=self.t.order_id)
        self.create(y2,T4)
        bad=self.obs(y2,"pending",T4,event_id="synthetic-y2-pend")
        with self.assertRaises(sqlite3.IntegrityError):self.j.observe(bad)
        self.assertIsNone(self.st.conn.execute("SELECT 1 FROM synthetic_provider_identity WHERE order_id=?",(y2.order_id,)).fetchone())
        good=replace(bad,payment_id="synthetic-payment-2",operation_id="synthetic-payment-2")
        self.assertEqual(self.j.observe(good),"pending")

    def test_late_conflict_or_paid_blocks_additional_intent(self):
        self.switch()
        self.assertEqual(self.j.observe(self.obs(self.y,"succeeded",T3,event_id="synthetic-late")),"review")
        self.st.close_current();self.reopen();self.j=ProviderJournal(self.st)
        self.assertEqual(self.j.observe(self.obs(self.y,"canceled")),"review")
        self.assertEqual(self.j.observe(self.obs(self.t,"succeeded",T4,event_id="synthetic-succ")),"paid-unverified")
        with self.assertRaises(ValueError):self.create(replace(self.t,order_id="synthetic-new",intent_id="synthetic-new-intent",predecessor=None,consent_id="synthetic-new-consent"),T4)

    def test_fixture_payment_cannot_credit_canonical_ledger(self):
        self.create()
        with self.assertRaises(sqlite3.IntegrityError):
            self.st.record_payment(self.firm,"yookassa","unknown-payment","2000.00",30)
        self.j.observe(self.obs(self.y, "succeeded"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.st.record_payment(self.firm,"yookassa","synthetic-payment","2000.00",30)
        self.assertIsNone(self.st.payment_order(self.y.order_id)["credited_until"])

    def test_gate_off_no_new_writes_and_production_refuses_fixture(self):
        self.create();self.st.close_current()
        with patch.dict(os.environ,{"PAYMENT_PROVIDER_PROVENANCE_SYNTHETIC":"0"}):
            self.reopen()
            with self.assertRaises(ValueError):ProviderJournal(self.st)
            with self.assertRaises(ValueError):self.st.create_payment_order(self.y.order_id,self.firm,self.y.merchant,"2000.00",30)
            self.st.close_current()
            with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
                with self.assertRaises(RuntimeError):Storage(self.path)
        self.reopen();self.j=ProviderJournal(self.st)

    def test_malformed_schema_restart_refuses(self):
        # Reversible synthetic-only corruption.
        self.st.conn.execute("DROP TRIGGER synthetic_provider_bound_no_update");self.st.conn.commit();self.st.close_current()
        with self.assertRaises(RuntimeError):Storage(self.path)
        # Recreate exact trigger in fixture only to make tearDown validate historical row.
        from admincenter.provider_order_provenance import _SCHEMA
        c=sqlite3.connect(self.path)
        c.execute(_SCHEMA["synthetic_provider_bound_no_update"]);c.commit();c.close()
        self.reopen();self.j=ProviderJournal(self.st)

    def test_versioned_selection_immutable_and_gated(self):
        publish_synthetic_version(self.st.conn,version=1,amount_minor=250037,policy_id="synthetic-versioned",published_at=T0,effective_at=T0)
        a=SyntheticTariffSelection(1,250037,"synthetic-versioned","a"*64)
        b=SyntheticTariffSelection(1,250037,"synthetic-versioned","b"*64)
        y=replace(self.y,amount_minor=250037,policy="synthetic-versioned",tariff_selection=a)
        t=replace(self.t,amount_minor=250037,policy="synthetic-versioned",tariff_selection=b)
        self.create(y)
        self.j.observe(self.obs(y,"canceled"))
        with self.assertRaises(ValueError):self.create(self.t,T2)
        self.assertEqual(self.create(t,T2),"created")
        self.assertEqual(tariff_snapshot(self.st.conn,t.order_id)["amount_minor"],250037)
        self.assertEqual(tariff_snapshot(self.st.conn,t.order_id)["provider"],"tochka")

    def test_two_workers_only_one_switch(self):
        self.create();self.j.observe(self.obs(self.y,"canceled"))
        barrier=threading.Barrier(2);results=[]
        def attempt(s):
            st=Storage(self.path)
            try:
                j=ProviderJournal(st);barrier.wait(timeout=10)
                results.append(j.create(s,accepted_at=T2,confirmed=True))
            except (ValueError,sqlite3.IntegrityError):
                results.append("denied")
            finally:st.close_current()
        a=threading.Thread(target=attempt,args=(self.t,))
        b=threading.Thread(target=attempt,args=(replace(self.t,order_id="synthetic-other",consent_id="synthetic-oth-consent"),))
        a.start();b.start();a.join(15);b.join(15)
        self.assertFalse(a.is_alive() or b.is_alive())
        self.assertCountEqual(results,["created","denied"])

    def test_malformed_snapshot_or_event_no_partial_rows(self):
        for bad in (replace(self.y,amount_minor=250037),replace(self.y,channel="phone"),replace(self.y,test=False),replace(self.y,order_id="historic")):
            with self.assertRaises(ValueError):self.create(bad)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM synthetic_provider_orders").fetchone()[0],0)
        self.create()
        for bad in (self.obs(self.y,final_get=False),self.obs(replace(self.y,merchant="synthetic-other")),self.obs(self.y,operation_id="synthetic-other")):
            with self.assertRaises(ValueError):self.j.observe(bad)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM synthetic_provider_identity").fetchone()[0],0)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM synthetic_provider_journal").fetchone()[0],0)

if __name__=="__main__":
    unittest.main()
