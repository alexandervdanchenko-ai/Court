"""Strict synthetic canonical settlement rehearsal; no live receipts or bank."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import sqlite3
import threading
import unittest

import test_tochka_purchase_reservation as T
from admincenter import tochka_purchase_reservation as R
from admincenter import tochka_provider_contract as P
from admincenter import tochka_canonical_settlement_rehearsal as S


def utc(t):
    return datetime.fromtimestamp(t,timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SettlementTests(unittest.TestCase):
    def setUp(self):
        T.ReservationTests.setUp(self)
        self.assertFalse(R._has_table(self.c,S.EVIDENCE))
        with self.assertRaises(S.SettlementError):
            S.SettlementRehearsal(self.c,fixture=True)
        self.c.execute("BEGIN IMMEDIATE")
        S.install_fixture_schema(self.c,fixture=True)
        self.c.rollback()
        self.assertFalse(R._has_table(self.c,S.EVIDENCE))
        self.c.execute("BEGIN IMMEDIATE")
        S.install_fixture_schema(self.c,fixture=True)
        self.c.commit()
        self.s=S.SettlementRehearsal(self.c,fixture=True)

    new_owner=T.ReservationTests.new_owner
    seed=T.ReservationTests.seed
    insert_authorization=T.ReservationTests.insert_authorization
    row=T.ReservationTests.row
    created=T.ReservationTests.created
    no_credit=T.ReservationTests.no_credit
    connection=T.ReservationTests.connection
    _grant=T.ReservationTests._grant

    def evidence(self,pr,token,suffix="one",*,operation=None):
        op=operation or "operation-"+suffix
        self.r.reserve(pr,token,self.now)
        claim=self.r.claim(pr,token,self.now)
        self.r.finalize(pr,claim,self.now,http_status=200,raw=self.created(pr,op))
        o=pr.order
        value={"customerCode":o.customer_code,"merchantId":o.merchant_id,
               "operationId":op,"paymentLinkId":o.order_id,"amount":"2000.00",
               "status":"APPROVED","paymentType":"sbp","paymentMode":["sbp"],
               "preAuthorization":False,"paymentId":"payment-"+suffix,
               "transactionId":"transaction-"+suffix,"createdAt":utc(self.now),
               "paidAt":utc(self.now+1),"Order":[{"orderId":"approval-"+suffix,
                 "type":"approval","amount":"2000.00","time":utc(self.now+1)}]}
        raw=json.dumps({"Data":{"Operation":[value]}}).encode()
        f=S.FixtureFinancial(raw,self.now+1)
        candidate=P.observe_known_operation(self.r._view(self.row(pr)),pr,raw).candidate
        self.assertIsNotNone(candidate)
        # Separate fictional fiscal-registry object; this is only an evidence
        # model in tests, not actual independently authenticated receipt data.
        p=pr.policy
        receipt=S.FixtureFiscal("fixture-receipt-"+suffix,candidate.receipt_binding(),
            o.amount_minor,p.policy_id,p.evidence_digest,p.tax_system,p.vat_type,
            p.payment_object,p.payment_method,self.now+2)
        return f,receipt

    def count(self,table):
        self.assertIn(table,("payments",S.EVIDENCE))
        return self.c.execute("SELECT COUNT(*) FROM "+table).fetchone()[0]

    def test_fixture_hard_gate_no_actual_authority(self):
        with self.assertRaises(S.SettlementError):S.SettlementRehearsal(self.c)
        pr,token,_,_=self.seed()
        f,r=self.evidence(pr,token)
        wrong=replace(pr,order=replace(pr.order,customer_code="Other0001"))
        with self.assertRaises(S.SettlementError):
            self.s.reconcile_fixture(wrong,f,r,self.now+2)
        with self.assertRaises(S.SettlementError):
            self.s.reconcile_fixture(pr,replace(f,source="bank-production"),r,self.now+2)
        with self.assertRaises(S.SettlementError):
            self.s.reconcile_fixture(pr,f,replace(r,source="fiscal-production"),self.now+2)
        self.no_credit(pr)

    def test_first_payment_replaces_trial_and_replays_once(self):
        pr,token,firm,_=self.seed()
        trial=self.st.firm(firm)["paid_until"]
        self.assertIsNotNone(trial)
        # Simulate trial still active with 7 days left.
        self.c.execute("UPDATE firms SET paid_until=? WHERE id=?",(T.iso(self.now+7*86400),firm));self.c.commit()
        f,r=self.evidence(pr,token)
        result=self.s.reconcile_fixture(pr,f,r,self.now+2)
        self.assertEqual(result.state,"settled_fixture")
        self.assertEqual(result.credited_until,T.iso(self.now+2+30*86400))
        self.assertEqual(self.count("payments"),1)
        self.assertEqual(self.count(S.EVIDENCE),1)
        self.assertEqual(self.st.personal_entitlement(firm,
                         datetime.fromtimestamp(self.now+2,timezone.utc).replace(tzinfo=None))["subscription_kind"],"paid")
        replay=self.s.reconcile_fixture(pr,replace(f,observed_at=self.now+3),
                                      replace(r,observed_at=self.now+3),self.now+3)
        self.assertEqual((replay.state,replay.credited_until),("settled_replay",result.credited_until))
        self.assertEqual(self.count("payments"),1)

    def test_paid_renewal_extends_existing_term_once(self):
        pr,token,firm,v=self.seed()
        f,r=self.evidence(pr,token)
        first=self.s.reconcile_fixture(pr,f,r,self.now+2)
        self.now+=10
        second,token,_,_=self.seed(owner=(token,firm,v["account_id"],pr.order.receipt_email))
        f2,r2=self.evidence(second,token,"two")
        result=self.s.reconcile_fixture(second,f2,r2,self.now+2)
        self.assertEqual(result.credited_until,T.iso(self.now-10+2+60*86400))
        self.assertEqual(self.count("payments"),2)
        self.assertEqual(self.s.reconcile_fixture(second,f2,r2,self.now+3).credited_until,result.credited_until)

    def test_missing_or_mismatched_fiscal_never_credits(self):
        pr,token,_,_=self.seed();f,r=self.evidence(pr,token)
        for bad in (None, replace(r,payment_binding="f"*64),replace(r,amount_minor=1),
                    replace(r,currency="USD"),replace(r,method="card"),replace(r,tax_system="osn"),
                    replace(r,policy_evidence_digest="f"*64),replace(r,payment_method="full_prepayment"),
                    replace(r,result="pending"),replace(r,observed_at=self.now),
                    replace(r,receipt_reference="not-fixture")):
            with self.subTest(bad=type(bad).__name__),self.assertRaises(S.SettlementError):
                self.s.reconcile_fixture(pr,f,bad,self.now+2)
        self.no_credit(pr);self.assertEqual(self.count(S.EVIDENCE),0)

    def test_pending_refund_and_wrong_bank_identity_never_credits(self):
        pr,token,_,_=self.seed();f,r=self.evidence(pr,token)
        for key,val in (("status","CREATED"),("paymentType","card"),("amount","1.00"),
                        ("customerCode","Wrong0001"),("merchantId","200000000009992"),
                        ("paymentLinkId","wrong-order"),("paymentId",""),
                        ("paidAt",utc(self.now+100)),("createdAt",utc(self.now-1))):
            obj=json.loads(f.raw);obj["Data"]["Operation"][0][key]=val
            with self.subTest(key=key),self.assertRaises(S.SettlementError):
                self.s.reconcile_fixture(pr,replace(f,raw=json.dumps(obj).encode()),r,self.now+2)
        obj=json.loads(f.raw);obj["Data"]["Operation"][0]["Order"].append(
            {"orderId":"refund-fixture","type":"refund","amount":"2000.00","time":utc(self.now+1)})
        with self.assertRaises(S.SettlementError):
            self.s.reconcile_fixture(pr,replace(f,raw=json.dumps(obj).encode()),r,self.now+2)
        self.no_credit(pr);self.assertEqual(self.count(S.EVIDENCE),0)

    def test_comp_grant_after_accepted_operation_holds_new_credit(self):
        pr,token,firm,v=self.seed();f,r=self.evidence(pr,token)
        self._grant(firm,v["account_id"])
        with self.assertRaisesRegex(R.ReservationError,"complimentary_access_active"):
            self.s.reconcile_fixture(pr,f,r,self.now+2)
        self.no_credit(pr)

    def test_revoked_browser_session_does_not_turn_confirmed_payment_into_retry(self):
        pr,token,firm,v=self.seed();f,r=self.evidence(pr,token)
        self.c.execute("UPDATE account_sessions SET revoked_at=? WHERE token_hash=?",
                       (self.now+1,v["session_digest"]));self.c.commit()
        result=self.s.reconcile_fixture(pr,f,r,self.now+2)
        self.assertEqual(result.state,"settled_fixture")
        self.assertEqual(self.count("payments"),1)

    def test_atomic_rollback_and_retry_same_evidence(self):
        pr,token,firm,v=self.seed();f,r=self.evidence(pr,token)
        before=self.st.firm(firm)["paid_until"]
        self.c.execute(f"CREATE TRIGGER fixture_fail_settlement BEFORE INSERT ON {S.EVIDENCE} BEGIN SELECT RAISE(ABORT,'fixture'); END")
        self.c.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            self.s.reconcile_fixture(pr,f,r,self.now+2)
        self.no_credit(pr);self.assertEqual(self.st.firm(firm)["paid_until"],before)
        self.assertEqual(self.count(S.EVIDENCE),0)
        self.c.execute("DROP TRIGGER fixture_fail_settlement");self.c.commit()
        self.assertEqual(self.s.reconcile_fixture(pr,f,r,self.now+2).state,"settled_fixture")
        self.assertEqual(self.count("payments"),1)

    def test_individual_bank_id_or_fiscal_ref_collision(self):
        pr,token,_,_=self.seed();f,r=self.evidence(pr,token)
        self.s.reconcile_fixture(pr,f,r,self.now+2)
        for field in ("paymentId","transactionId"):
            other,ot,_,_=self.seed("other-"+field)
            f2,r2=self.evidence(other,ot,field)
            obj=json.loads(f2.raw);obj["Data"]["Operation"][0][field]=json.loads(f.raw)["Data"]["Operation"][0][field]
            raw=json.dumps(obj).encode()
            c=P.observe_known_operation(self.r._view(self.row(other)),other,raw).candidate
            with self.assertRaisesRegex(S.SettlementError,"fixture_evidence_collision"):
                self.s.reconcile_fixture(other,replace(f2,raw=raw),replace(r2,payment_binding=c.receipt_binding()),self.now+2)
        other,ot,_,_=self.seed("other-receipt")
        f2,r2=self.evidence(other,ot,"receipt")
        with self.assertRaisesRegex(S.SettlementError,"fixture_evidence_collision"):
            self.s.reconcile_fixture(other,f2,replace(r2,receipt_reference=r.receipt_reference),self.now+2)
        self.assertEqual(self.count("payments"),1)

    def test_concurrent_replay_one_credit(self):
        pr,token,_,_=self.seed();f,r=self.evidence(pr,token)
        gate=threading.Barrier(2);results=[];errors=[]
        def worker():
            c=None
            try:
                c=self.connection();s=S.SettlementRehearsal(c,fixture=True)
                gate.wait(timeout=5);results.append(s.reconcile_fixture(pr,f,r,self.now+2))
            except BaseException as e:errors.append(str(e))
            finally:
                if c is not None:c.close()
        threads=[threading.Thread(target=worker) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(timeout=15)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors,[])
        self.assertEqual({x.state for x in results},{"settled_fixture","settled_replay"})
        self.assertEqual(len({x.credited_until for x in results}),1)
        self.assertEqual(self.count("payments"),1)

    def test_immutable_evidence_and_modified_replay_denied(self):
        pr,token,_,_=self.seed();f,r=self.evidence(pr,token)
        self.s.reconcile_fixture(pr,f,r,self.now+2)
        row=self.c.execute(f"SELECT * FROM {S.EVIDENCE}").fetchone()
        for sql,param in [
           (f"UPDATE {S.EVIDENCE} SET receipt_reference=? WHERE order_id=?",("fixture-receipt-other",pr.order.order_id)),
           (f"DELETE FROM {S.EVIDENCE} WHERE order_id=?",(pr.order.order_id,)),
           (f"INSERT OR REPLACE INTO {S.EVIDENCE} VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",tuple(row)),
        ]:
            with self.assertRaises(sqlite3.IntegrityError):self.c.execute(sql,param)
            self.c.rollback()
        with self.assertRaisesRegex(S.SettlementError,"fixture_settlement_mismatch"):
            self.s.reconcile_fixture(pr,f,replace(r,receipt_reference="fixture-receipt-changed"),self.now+2)
        self.assertEqual(self.count("payments"),1)
