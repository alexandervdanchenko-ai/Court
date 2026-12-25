"""Actual SQLite migration, account sessions and canonical order consent."""
import hashlib
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import uuid
from datetime import datetime,timezone

from admincenter.accounts import Accounts
from admincenter.storage import Storage, CheckoutPending
from admincenter.versioned_tariff import SyntheticTariffSelection,publish_synthetic_version,snapshot
from admincenter.versioned_checkout_consent import SyntheticCheckoutConsent,_ConsentBinding,is_consented,SHOP,TTL


def echo(q):
    return {k:q[k] for k in ("quote_id","version","amount_minor","currency","period_days","effective_at")}


class ConsentTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"development","PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1",
                                   "PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC":"0"},clear=True)
        env.start();self.addCleanup(env.stop)
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"test.db"
        self.now=int(time.time())
        self.reopen()
        self.token,self.firm=self.account("a")
        # Previous payment is a fixture ledger entry only; freeze actual paid
        # period and prior tariff/trial. No provider or real payment.
        self.st.record_payment(self.firm,"synthetic-legacy","fixture-prior-payment","2000.00",30)
        self.prior=self.st.firm(self.firm)
        self.oldtrial=self.ac._account("a@example.invalid")["trial_until"]
        self.assertFalse(self.st.conn.execute("SELECT 1 FROM sqlite_master WHERE name='synthetic_tariff_quotes'").fetchone())
        self.st.close_current()
        os.environ["PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC"]="1"
        self.reopen();self.service=SyntheticCheckoutConsent(self.ac)

    def reopen(self):
        self.st=Storage(self.path);self.addCleanup(self.st.close_current)
        self.ac=Accounts(self.st,clock=lambda:self.now)

    def account(self,name):
        email=f"{name}@example.invalid"
        _,token=self.ac.challenge(email,"register","synthetic")
        self.ac.complete_challenge(token,"synthetic-only-password","register","synthetic")
        session,_=self.ac.login(email,"synthetic-only-password","synthetic")
        self.assertTrue(session)
        return session,self.ac._account(email)["firm_id"]

    def tearDown(self):
        self.assertEqual(self.st.firm(self.firm),self.prior)
        self.assertEqual(self.ac._account("a@example.invalid")["trial_until"],self.oldtrial)
        self.assertEqual(self.st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)

    def iso(self,seconds=0):
        return datetime.fromtimestamp(self.now+seconds,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def publish(self,version=1,minor=250037,effective=0):
        publish_synthetic_version(self.st.conn,version=version,amount_minor=minor,
            policy_id=f"synthetic-v{version}",published_at=self.iso(-60),effective_at=self.iso(effective))

    def quote(self):
        return self.service.quote(self.token)

    def accept(self,q,oid=None,**kw):
        return self.service.accept(self.token,oid or str(uuid.uuid4()),echo(q),confirmed=True,**kw)

    def counts(self):
        return tuple(self.st.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in (
            "payment_orders","payment_order_tariff_snapshots","synthetic_tariff_consents"))

    def test_exact_quote_accepted_atomically_and_retry_across_restart(self):
        self.publish()
        q=self.quote()
        self.assertEqual(self.quote(),q)
        self.assertFalse(q["can_pay"]);self.assertNotIn("session_digest",q)
        self.assertEqual(q["amount_minor"],250037)
        oid=str(uuid.uuid4())
        result=self.accept(q,oid)
        self.assertEqual(result["amount"],"2500.37");self.assertFalse(result["can_pay"])
        self.assertEqual(self.counts(),(1,1,1));self.assertTrue(is_consented(self.st.conn,oid))
        canonical=self.st.payment_order(oid)
        self.assertEqual(canonical["shop_id"],SHOP);self.assertIsNone(canonical["provider_payment_id"])
        self.assertIsNone(canonical["credited_until"]);self.assertEqual(canonical["save_method"],0)
        self.st.close_current();self.reopen();self.service=SyntheticCheckoutConsent(self.ac)
        self.assertEqual(self.accept(q,oid),result)
        self.assertEqual(self.counts(),(1,1,1))
        self.assertEqual(self.st.payment_order(oid),canonical)

    def test_exact_echo_and_explicit_confirmation(self):
        self.publish();q=self.quote()
        for k,bad in (("version",2),("amount_minor",250038),("amount_minor",250037.0),("currency","USD"),
                      ("period_days",31),("effective_at","fake"),("quote_id",str(uuid.uuid4()))):
            with self.subTest(k=k,bad=bad),self.assertRaises(ValueError):
                self.service.accept(self.token,str(uuid.uuid4()),{**echo(q),k:bad},confirmed=True)
        for confirmed in (False,1,"yes"):
            with self.assertRaises(ValueError):self.service.accept(self.token,str(uuid.uuid4()),echo(q),confirmed=confirmed)
        with self.assertRaises(ValueError):
            self.service.accept(self.token,str(uuid.uuid4()),{**echo(q),"consent_digest":"a"*64},confirmed=True)
        self.assertEqual(self.counts(),(0,0,0))

    def test_stale_price_and_expired_quote(self):
        self.publish();q=self.quote()
        self.now+=TTL
        with self.assertRaises(ValueError):self.accept(q)
        self.assertEqual(self.counts(),(0,0,0))
        q=self.quote()
        self.now+=1;self.publish(2,300001)
        with self.assertRaises(ValueError):self.accept(q)
        new=self.quote()
        self.assertEqual(new["amount_minor"],300001);self.assertNotEqual(new["quote_id"],q["quote_id"])
        self.assertEqual(self.accept(new)["amount"],"3000.01")

    def test_no_quote_until_effective(self):
        self.publish(effective=10)
        with self.assertRaises(ValueError):self.quote()
        self.now+=10
        self.assertEqual(self.quote()["version"],1)

    def test_cross_account_and_same_account_other_session_denied(self):
        self.publish();q=self.quote()
        other,_=self.account("b")
        with self.assertRaises(ValueError):self.service.accept(other,str(uuid.uuid4()),echo(q),confirmed=True)
        second,_=self.ac.login("a@example.invalid","synthetic-only-password","synthetic")
        with self.assertRaises(ValueError):self.service.accept(second,str(uuid.uuid4()),echo(q),confirmed=True)
        self.assertEqual(self.counts(),(0,0,0))
        self.ac.logout(self.token)
        with self.assertRaises(ValueError):self.accept(q)

    def test_one_quote_one_order_retry_old_price_only(self):
        self.publish();q=self.quote();oid=str(uuid.uuid4())
        first=self.accept(q,oid)
        with self.assertRaises(ValueError):self.accept(q)
        self.now+=TTL+10;self.publish(2,300001)
        self.assertEqual(self.accept(q,oid),first)
        fresh=self.quote()
        with self.assertRaises(ValueError):self.accept(fresh,oid)
        with self.assertRaises(CheckoutPending):self.accept(fresh)
        self.assertEqual(self.counts(),(1,1,1))
        self.assertEqual(snapshot(self.st.conn,oid)["amount_minor"],250037)

    def test_manufactured_selection_denied_in_new_stage(self):
        self.publish()
        fake=SyntheticTariffSelection(1,250037,"synthetic-v1","a"*64)
        with self.assertRaises(ValueError):
            self.st.create_payment_order(str(uuid.uuid4()),self.firm,SHOP,"2500.37",30,
                personal_limit=True,browser_single_pending=True,tariff_selection=fake)
        self.assertEqual(self.counts(),(0,0,0))

    def test_old_pending_qr_immutable_and_blocks_second_order(self):
        old=str(uuid.uuid4())
        prior=self.st.create_payment_order(old,self.firm,"old-shop","2000.00",30)
        self.publish();q=self.quote()
        with self.assertRaises(CheckoutPending):self.accept(q)
        self.assertEqual(self.st.payment_order(old),prior)
        self.assertEqual(self.counts(),(1,0,0))
        self.st.observe_order_payment(old,"old-shop",{"id":"fixture-old","status":"canceled","paid":False,
            "metadata":{"order_id":old,"firm_id":str(self.firm)},"recipient":{"account_id":"old-shop"},
            "amount":{"value":"2000.00","currency":"RUB"},"payment_method":{"type":"sbp","saved":False}})
        self.assertEqual(self.accept(q)["amount"],"2500.37")
        self.assertEqual(self.st.payment_order(old)["amount"],"2000.00")
        self.assertEqual(self.counts(),(2,1,1))

    def test_after_order_insert_failure_rolls_back_order_quote_not_consumed(self):
        self.publish();q=self.quote();oid=str(uuid.uuid4())
        with patch.object(_ConsentBinding,"record",side_effect=RuntimeError("fixture failure")):
            with self.assertRaises(RuntimeError):self.accept(q,oid)
        self.assertEqual(self.counts(),(0,0,0))
        self.assertEqual(self.accept(q,oid)["amount"],"2500.37")
        self.assertEqual(self.counts(),(1,1,1))

    def test_two_independent_sqlite_connections_competing_quote(self):
        self.publish();q=self.quote()
        barrier=threading.Barrier(2);results=[]
        def attempt():
            st=Storage(self.path)
            try:
                ac=Accounts(st,clock=lambda:self.now)
                service=SyntheticCheckoutConsent(ac)
                barrier.wait(timeout=10)
                service.accept(self.token,str(uuid.uuid4()),echo(q),confirmed=True)
                results.append("accepted")
            except (ValueError,sqlite3.IntegrityError):
                results.append("denied")
            finally:st.close_current()
        a=threading.Thread(target=attempt);b=threading.Thread(target=attempt)
        a.start();b.start();a.join(15);b.join(15)
        self.assertFalse(a.is_alive() or b.is_alive())
        self.assertCountEqual(results,["accepted","denied"]);self.assertEqual(self.counts(),(1,1,1))

    def test_immutable_consent_and_no_credit(self):
        self.publish();q=self.quote();oid=self.accept(q)["order_id"]
        with self.assertRaises(ValueError):self.st.apply_order_payment(oid,SHOP,{},credit=True)
        with self.assertRaises(sqlite3.IntegrityError):self.st.record_payment(self.firm,"yookassa","some-fixture","2500.37",30)
        for sql,param in (
             ("UPDATE synthetic_tariff_quotes SET amount_minor=299999 WHERE quote_id=?",q["quote_id"]),
             ("DELETE FROM synthetic_tariff_quotes WHERE quote_id=?",q["quote_id"]),
             ("INSERT OR REPLACE INTO synthetic_tariff_quotes SELECT * FROM synthetic_tariff_quotes WHERE quote_id=?",q["quote_id"]),
             ("UPDATE synthetic_tariff_consents SET consent_digest='fake' WHERE quote_id=?",q["quote_id"]),
             ("DELETE FROM synthetic_tariff_consents WHERE quote_id=?",q["quote_id"]),
             ("UPDATE payment_orders SET credited_until='2099-01-01' WHERE order_id=?",oid)):
            with self.subTest(sql=sql),self.assertRaises(sqlite3.IntegrityError):
                self.st.conn.execute(sql,(param,))
            self.st.conn.rollback()
        self.assertEqual(self.counts(),(1,1,1))

    def test_session_loss_before_commit_rolls_back(self):
        self.publish();q=self.quote();oid=str(uuid.uuid4())
        original=self.ac.session
        calls=[0]
        def expire(token):
            calls[0]+=1
            return original(token) if calls[0]<3 else None
        with patch.object(self.ac,"session",side_effect=expire):
            with self.assertRaises(ValueError):self.accept(q,oid)
        self.assertEqual(self.counts(),(0,0,0))
        self.assertEqual(self.accept(q,oid)["amount"],"2500.37")

    def test_restart_rejects_malformed_schema_without_touching_history(self):
        self.st.conn.execute("DROP TRIGGER synthetic_tariff_quote_insert");self.st.conn.commit();self.st.close_current()
        with self.assertRaises(RuntimeError):Storage(self.path)
        from admincenter.versioned_checkout_consent import _SCHEMA
        c=sqlite3.connect(self.path);c.execute(_SCHEMA["synthetic_tariff_quote_insert"]);c.commit();c.close()
        self.reopen();self.service=SyntheticCheckoutConsent(self.ac)

    def test_fresh_database_enabled_before_accounts_schema(self):
        fresh=Storage(Path(self.tmp.name)/"fresh.db")
        try:
            ac=Accounts(fresh,clock=lambda:self.now)
            _,token=ac.challenge("fresh@example.invalid","register","synthetic")
            ac.complete_challenge(token,"synthetic-only-password","register","synthetic")
            login,_=ac.login("fresh@example.invalid","synthetic-only-password","synthetic")
            publish_synthetic_version(fresh.conn,version=1,amount_minor=250037,policy_id="synthetic-fresh",
                                      published_at=self.iso(-60),effective_at=self.iso())
            service=SyntheticCheckoutConsent(ac)
            q=service.quote(login)
            self.assertEqual(service.accept(login,str(uuid.uuid4()),echo(q),confirmed=True)["amount"],"2500.37")
            self.assertEqual(fresh.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
        finally:fresh.close_current()

    def test_gate_off_and_production_fixture_refusal(self):
        self.publish();q=self.quote();self.st.close_current()
        with patch.dict(os.environ,{"PAYMENT_VERSIONED_CHECKOUT_CONSENT_SYNTHETIC":"0"}):
            self.reopen()
            with self.assertRaises(ValueError):SyntheticCheckoutConsent(self.ac)
            self.st.close_current()
            with patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"}):
                with self.assertRaises(RuntimeError):Storage(self.path)
        self.reopen();self.service=SyntheticCheckoutConsent(self.ac)
        self.assertEqual(self.quote(),q)

if __name__=="__main__":
    unittest.main()
