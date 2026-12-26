"""Canonical-schema acceptance in temporary SQLite; no live data or I/O.

The trusted future issuer is simulated ONLY by direct fixture SQL. The
reservation module may not create a quote, order, tariff, fiscal approval,
provider request, payment or license.
"""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import sqlite3
import tempfile
import threading
import unittest
import uuid
from unittest.mock import patch

from admincenter.accounts import ACCOUNT_SCHEMA, _token
from admincenter.storage import Storage
from admincenter.tochka_provider_contract import (
    PreparedCreate, ProviderOrder, FiscalInstructions, AttemptPhase,
)
from admincenter import tochka_purchase_reservation as R

CUSTOMER="Fict00001"
MERCHANT="200000000009991"
POLICY="policy-approved-fixture-v1"
ORIGIN="https://pay.example.invalid"
EVIDENCE="a"*64
AMOUNT=200000


def iso(now):
    return datetime.fromtimestamp(now,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class ReservationTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"},clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.now=1800000000
        self.temp=tempfile.TemporaryDirectory(prefix="cm-reservation-test-")
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"canonical.sqlite"
        self.st=Storage(self.path)
        self.addCleanup(self.st.close_current)
        self.c=self.st.conn
        self.c.executescript(ACCOUNT_SCHEMA)
        self.c.execute("INSERT INTO tariff_price_versions VALUES(1,?,'RUB',30,?,?,?)",
                       (AMOUNT,POLICY,iso(self.now-10),iso(self.now-10)))
        self.c.commit()
        self.assertFalse(R._has_table(self.c,R.AUTH))
        with self.assertRaises(R.ReservationError):R.PurchaseReservations(self.c)
        self.c.execute("BEGIN IMMEDIATE")
        R.install_schema(self.c)
        self.c.rollback()
        self.assertFalse(R._has_table(self.c,R.AUTH))
        self.c.execute("BEGIN IMMEDIATE")
        R.install_schema(self.c)
        self.c.commit()
        self.r=R.PurchaseReservations(self.c)

    def new_owner(self,name):
        firm=self.st.create_firm("temporary fixture",days=0)
        token=uuid.uuid4().hex+"x"*11
        email=name+"@example.invalid"
        aid=self.c.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?)",
                           (email,"fictional",firm,self.now-5,self.now-5+7*86400)).lastrowid
        self.c.execute("INSERT INTO account_sessions(token_hash,account_id,kind,expires_at) VALUES(?,?,'web',?)",
                       (_token(token),aid,self.now+3600))
        self.c.commit()
        return token,firm,aid,email

    def seed(self,name="buyer",owner=None,provider="tochka",auth_changes=None,with_auth=True):
        token,firm,aid,email=owner or self.new_owner(name)
        oid="order-"+uuid.uuid4().hex
        qid="quote-"+uuid.uuid4().hex
        consent=uuid.uuid4().hex+uuid.uuid4().hex
        p=FiscalInstructions(POLICY,EVIDENCE,"usn_income","none","service","full_payment",(ORIGIN,))
        order=ProviderOrder(CUSTOMER,MERCHANT,oid,AMOUNT,30,POLICY,consent,"30-day access","30-day access",email,30)
        pr=PreparedCreate(order,p)
        self.c.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,save_method,method_fingerprint,created_at) VALUES(?,?,?,?,?,'RUB',30,'manual',0,'',?)",
                       (oid,firm,provider,MERCHANT,"2000.00",iso(self.now)))
        self.c.execute("INSERT INTO payment_order_tariff_snapshots VALUES(?,?,?,?,?,?,'RUB',30,?,?,?)",
                       (oid,1,firm,provider,MERCHANT,AMOUNT,POLICY,iso(self.now),consent))
        self.c.commit()
        values=dict(order_id=oid,quote_id=qid,account_id=aid,firm_id=firm,
                    session_digest=_token(token),customer_code=CUSTOMER,merchant_id=MERCHANT,
                    version=1,amount_minor=AMOUNT,policy_id=POLICY,consent_digest=consent,
                    fiscal_evidence_digest=EVIDENCE,request_digest=pr.request_digest,
                    accepted_at=self.now,dispatch_expires_at=self.now+600)
        values.update(auth_changes or {})
        if with_auth:
            self.insert_authorization(values)
        return pr,token,firm,values

    def insert_authorization(self,values,replace_row=False):
        # Test-only stand-in for the future actual trusted issuer.
        op="INSERT OR REPLACE" if replace_row else "INSERT"
        try:
            self.c.execute(op+" INTO "+R.AUTH+"("+",".join(values)+") VALUES("+",".join("?" for _ in values)+")",
                           tuple(values.values()))
            self.c.commit()
        except BaseException:
            self.c.rollback()
            raise

    def row(self,pr):
        return self.c.execute(f"SELECT * FROM {R.ATTEMPT} WHERE order_id=?",(pr.order.order_id,)).fetchone()

    def created(self,pr,operation="operation-123"):
        data=pr.body()["Data"]
        data.pop("saveCard")
        data.update(status="CREATED",operationId=operation,paymentLink=ORIGIN+"/order/"+operation)
        return json.dumps({"Data":data},ensure_ascii=False).encode()

    def no_credit(self,pr):
        self.assertIsNone(self.st.payment_order(pr.order.order_id)["credited_until"])
        self.assertIsNone(self.st.payment_order(pr.order.order_id)["provider_payment_id"])
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)

    def connection(self):
        c=sqlite3.connect(self.path,timeout=10)
        c.row_factory=sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        return c

    def test_explicit_migration_dormant_idempotent_and_rollback(self):
        with self.assertRaises(R.ReservationError):R.install_schema(self.c)
        self.c.execute("BEGIN IMMEDIATE")
        R.install_schema(self.c)
        self.c.rollback()
        self.assertIsInstance(R.PurchaseReservations(self.c),R.PurchaseReservations)
        self.c.execute("BEGIN IMMEDIATE")
        self.c.execute("DROP TRIGGER tochka_purchase_attempt_no_delete")
        self.c.execute("CREATE TRIGGER tochka_purchase_attempt_no_delete BEFORE DELETE ON "+R.ATTEMPT+" BEGIN SELECT 1; END")
        with self.assertRaises(R.ReservationError):R.install_schema(self.c)
        self.c.rollback()
        self.assertIsInstance(R.PurchaseReservations(self.c),R.PurchaseReservations)

    def test_reserve_claim_finalize_and_no_credit(self):
        pr,token,_,_=self.seed()
        a=self.r.reserve(pr,token,self.now)
        self.assertEqual(a.phase,AttemptPhase.RESERVED)
        self.assertEqual(self.r.reserve(pr,token,self.now),a)
        claim=self.r.claim(pr,token,self.now)
        self.assertIsInstance(claim,R.DispatchClaim)
        self.assertEqual(self.row(pr)["phase"],"possibly_sent")
        self.assertNotIn(claim.claim_key,repr(claim))
        self.assertNotEqual(self.row(pr)["claim_digest"],claim.claim_key)
        self.assertIsNone(self.r.claim(pr,token,self.now))
        result=self.r.finalize(pr,claim,self.now,http_status=200,raw=self.created(pr))
        self.assertEqual(result.phase,AttemptPhase.OPERATION_BOUND)
        self.assertEqual(result.operation_id,"operation-123")
        self.assertEqual(self.r.finalize(pr,claim,self.now),result)
        self.assertIsNone(self.r.claim(pr,token,self.now))
        self.no_credit(pr)

    def test_missing_authority_and_non_tochka_rejected(self):
        pr,token,_,v=self.seed(with_auth=False)
        with self.assertRaises(R.ReservationError):self.r.reserve(pr,token,self.now)
        bad,other,_,v2=self.seed("wrongprovider",provider="yookassa",with_auth=False)
        with self.assertRaises(sqlite3.IntegrityError):self.insert_authorization(v2)
        with self.assertRaises(R.ReservationError):self.r.reserve(bad,other,self.now)

    def test_invalid_tariff_consent_merchant_or_quote_rejected(self):
        pr,token,firm,v=self.seed(with_auth=False)
        for change in ({"version":2},{"amount_minor":1},{"policy_id":"other"},
                       {"consent_digest":"f"*64},{"merchant_id":"200000000009992"},
                       {"quote_id":"synthetic-quote"},{"account_id":999},{"firm_id":999}):
            with self.subTest(change=change):
                with self.assertRaises(sqlite3.IntegrityError):self.insert_authorization({**v,**change})
        self.insert_authorization(v)
        with self.assertRaises(R.ReservationError):
            self.r.reserve(replace(pr,policy=replace(pr.policy,evidence_digest="f"*64)),token,self.now)
        with self.assertRaises(R.ReservationError):
            self.r.reserve(replace(pr,order=replace(pr.order,purpose="changed")),token,self.now)
        self.assertIsNone(self.row(pr))

    def test_owner_session_expiry_revocation_and_trial(self):
        pr,token,firm,v=self.seed()
        other,_,_,_=self.new_owner("another")
        with self.assertRaises(R.ReservationError):self.r.reserve(pr,other,self.now)
        with self.assertRaises(R.ReservationError):self.r.reserve(pr,token,self.now+600)
        self.r.reserve(pr,token,self.now)
        self.c.execute("UPDATE account_sessions SET revoked_at=? WHERE token_hash=?",(self.now,_token(token)));self.c.commit()
        with self.assertRaises(R.ReservationError):self.r.claim(pr,token,self.now)
        self.assertEqual(self.row(pr)["phase"],"reserved")
        self.c.execute("UPDATE account_sessions SET revoked_at=NULL WHERE token_hash=?",(_token(token),))
        self.c.execute("UPDATE personal_accounts SET trial_until=trial_until+1 WHERE firm_id=?",(firm,));self.c.commit()
        with self.assertRaises(R.ReservationError):self.r.claim(pr,token,self.now)
        self.assertEqual(self.row(pr)["phase"],"reserved")

    def test_revoke_after_dispatch_records_candidate_without_credit(self):
        pr,token,firm,v=self.seed()
        self.r.reserve(pr,token,self.now)
        claim=self.r.claim(pr,token,self.now)
        self.c.execute("UPDATE account_sessions SET revoked_at=? WHERE token_hash=?",(self.now,_token(token)));self.c.commit()
        result=self.r.finalize(pr,claim,self.now+601,http_status=200,raw=self.created(pr))
        self.assertEqual(result.phase,AttemptPhase.OPERATION_BOUND)
        self.no_credit(pr)

    def test_expired_session_prune_remains_compatible_with_committed_claim(self):
        pr,token,firm,v=self.seed()
        self.r.reserve(pr,token,self.now)
        claim=self.r.claim(pr,token,self.now)
        self.c.execute("DELETE FROM account_sessions WHERE expires_at<=?",(self.now+3600,));self.c.commit()
        with self.assertRaises(R.ReservationError):self.r.claim(pr,token,self.now+3600)
        result=self.r.finalize(pr,claim,self.now+3600,http_status=200,raw=self.created(pr))
        self.assertEqual(result.phase,AttemptPhase.OPERATION_BOUND)
        self.no_credit(pr)

    def test_review_blocks_replacement_even_if_canonical_canceled(self):
        pr,token,firm,v=self.seed()
        self.r.reserve(pr,token,self.now)
        claim=self.r.claim(pr,token,self.now)
        self.assertEqual(self.r.finalize(pr,claim,self.now).phase,AttemptPhase.REVIEW)
        self.assertIsNone(self.r.claim(pr,token,self.now))
        self.c.execute("UPDATE payment_orders SET provider_status='canceled' WHERE order_id=?",(pr.order.order_id,));self.c.commit()
        owner=(token,firm,v["account_id"],pr.order.receipt_email)
        with self.assertRaises(sqlite3.IntegrityError):self.seed(owner=owner)
        self.no_credit(pr)

    def test_wrong_claim_and_cross_order_operation_collision(self):
        p1,t1,_,_=self.seed("one")
        p2,t2,_,_=self.seed("two")
        self.r.reserve(p1,t1,self.now); self.r.reserve(p2,t2,self.now)
        c1=self.r.claim(p1,t1,self.now); c2=self.r.claim(p2,t2,self.now)
        with self.assertRaises(R.ReservationError):self.r.finalize(p1,c2,self.now)
        with self.assertRaises(R.ReservationError):self.r.finalize(p1,replace(c1,claim_key="z"*43),self.now)
        self.assertEqual(self.r.finalize(p1,c1,self.now,http_status=200,raw=self.created(p1)).phase,AttemptPhase.OPERATION_BOUND)
        self.assertEqual(self.r.finalize(p2,c2,self.now,http_status=200,raw=self.created(p2)).phase,AttemptPhase.REVIEW)
        self.no_credit(p1);self.no_credit(p2)

    def test_immutable_and_or_replace_guards(self):
        p1,t1,_,v1=self.seed("one");p2,t2,_,v2=self.seed("two")
        with self.assertRaises(sqlite3.IntegrityError):self.insert_authorization(v1,replace_row=True)
        self.r.reserve(p1,t1,self.now);self.r.reserve(p2,t2,self.now)
        c1=self.r.claim(p1,t1,self.now)
        sqls=[
          (f"DELETE FROM {R.AUTH} WHERE order_id=?",(p1.order.order_id,)),
          (f"UPDATE {R.AUTH} SET request_digest=? WHERE order_id=?",("f"*64,p1.order.order_id)),
          (f"DELETE FROM {R.ATTEMPT} WHERE order_id=?",(p1.order.order_id,)),
          (f"INSERT OR REPLACE INTO {R.ATTEMPT}(order_id,request_digest,phase,reserved_at) VALUES(?,?,?,?)",(p1.order.order_id,p1.request_digest,"reserved",self.now)),
          (f"UPDATE {R.ATTEMPT} SET phase='reserved',claim_digest=NULL,claimed_at=NULL WHERE order_id=?",(p1.order.order_id,)),
          (f"UPDATE OR REPLACE {R.ATTEMPT} SET phase='possibly_sent',claim_digest=?,claimed_at=? WHERE order_id=?",(self.row(p1)["claim_digest"],self.now,p2.order.order_id)),
        ]
        for sql,args in sqls:
            with self.subTest(sql=sql):
                with self.assertRaises(sqlite3.IntegrityError):self.c.execute(sql,args)
                self.c.rollback()
        self.assertEqual(self.row(p1)["phase"],"possibly_sent")
        self.assertEqual(self.row(p2)["phase"],"reserved")
        self.assertIsNotNone(c1)

    def test_two_connections_one_committed_claim(self):
        pr,token,_,_=self.seed()
        barrier=threading.Barrier(2)
        results=[];errors=[]
        def run():
            c=self.connection()
            try:
                lab=R.PurchaseReservations(c)
                lab.reserve(pr,token,self.now)
                barrier.wait(timeout=5)
                results.append(lab.claim(pr,token,self.now))
            except BaseException as e:errors.append(e)
            finally:c.close()
        threads=[threading.Thread(target=run) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(10)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors,[])
        self.assertEqual(sum(r is not None for r in results),1)
        self.assertEqual(self.row(pr)["phase"],"possibly_sent")
        self.no_credit(pr)

    @unittest.skipUnless(hasattr(os,"fork"),"native POSIX abrupt exit")
    def test_actual_process_exit_after_claim_commit_never_resends(self):
        pr,token,_,_=self.seed()
        self.r.reserve(pr,token,self.now)
        pid=os.fork()
        if pid==0:
            try:
                c=self.connection()
                child=R.PurchaseReservations(c)
                claim=child.claim(pr,token,self.now)
                os._exit(37 if claim is not None else 38)
            except BaseException:os._exit(39)
        _,status=os.waitpid(pid,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),37)
        c=self.connection()
        try:
            opened=R.PurchaseReservations(c)
            self.assertEqual(opened.reserve(pr,token,self.now).phase,AttemptPhase.DISPATCH_STARTED)
            self.assertIsNone(opened.claim(pr,token,self.now))
        finally:c.close()
        self.no_credit(pr)

    def test_synthetic_fixture_and_unmigrated_connection_rejected(self):
        self.c.execute("CREATE TABLE durable_fixture_marker(nonce TEXT)")
        self.c.commit()
        with self.assertRaises(R.ReservationError):R.PurchaseReservations(self.c)
        empty=sqlite3.connect(":memory:")
        empty.row_factory=sqlite3.Row
        empty.execute("PRAGMA foreign_keys=ON")
        try:
            with self.assertRaises(R.ReservationError):R.PurchaseReservations(empty)
        finally:empty.close()
