"""Pinned Linux SQLite tests; strictly fictional wire and independent receipt."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import os
import shutil
import threading
import unittest
import uuid
from unittest.mock import patch

from admincenter.accounts import _token
from admincenter.versioned_tariff import publish_synthetic_version
from admincenter.tochka_settlement_lab import BankReadback, FiscalReadback
from admincenter.tochka_durable_settlement import DurableSettlement, ORDER_TTL
from admincenter.tochka_durable_provider_bridge import (
    DurableProviderBridge, FIXTURE_CUSTOMER, FIXTURE_MERCHANT, FIXTURE_ORIGIN,
)
from admincenter.tochka_provider_contract import (
    AttemptPhase, FiscalInstructions, ProviderOrder, PreparedCreate, ProviderContractError,
)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"COURTMON_LICENSE_MODE":"development",
            "PAYMENT_VERSIONED_TARIFF_SYNTHETIC":"1","PAYMENT_TOCHKA_DURABLE_LAB":"1"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.now = 1800000000
        self.lab = DurableProviderBridge.create(lambda:self.now)
        self.handle = self.lab.handle
        self.addCleanup(shutil.rmtree, Path(self.handle.path).parent)
        self.addCleanup(lambda:self.lab.close())
        self.token,self.firm = self.account("a")
        self.other,self.other_firm = self.account("b")
        clock = patch("admincenter.storage._utcnow", side_effect=lambda:
                        datetime.fromtimestamp(self.now,timezone.utc).replace(tzinfo=None))
        clock.start()
        self.addCleanup(clock.stop)
        when = datetime.fromtimestamp(self.now-10,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        publish_synthetic_version(self.lab.c, version=1, amount_minor=200000,
              policy_id="synthetic-v1",published_at=when,effective_at=when)

    def account(self, name):
        token = uuid.uuid4().hex + 'x'*11
        f = self.lab.st.create_firm("fixture",days=0)
        a = self.lab.c.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?)",
                (name+"@example.invalid","fixture-only",f,self.now,self.now+7*86400)).lastrowid
        self.lab.c.execute("INSERT INTO account_sessions(token_hash,account_id,kind,expires_at) VALUES(?,?,'web',?)",
                (_token(token),a,self.now+4*3600))
        self.lab.c.commit()
        return token,f

    def restart(self):
        self.lab.close()
        self.lab = DurableProviderBridge(self.handle,lambda:self.now)

    def order(self, token=None):
        token = token or self.token
        oid = self.lab.accept(token,self.lab.quote(token),confirmed=True)
        m,o,v = self.lab._bound(token,oid)
        p = FiscalInstructions(v["policy_id"], "a"*64, "usn_income","none","service",
                               "full_payment",(FIXTURE_ORIGIN,))
        order = ProviderOrder(FIXTURE_CUSTOMER,FIXTURE_MERCHANT,oid,v["amount_minor"],30,
                              v["policy_id"],m["consent_digest"],"30-day access",
                              "30-day access",self.lab._owner(token)["email"],30)
        return oid,PreparedCreate(order,p)

    def count(self, table):
        assert table in ("durable_mock_create","durable_create_attempt","payments")
        return self.lab.c.execute("SELECT COUNT(*) FROM "+table).fetchone()[0]

    def phase(self, oid):
        return self.lab._attempt(oid).phase

    def no_credit(self, oid):
        self.assertIsNone(self.lab.st.payment_order(oid)["credited_until"])
        self.assertEqual(self.count("payments"),0)

    def test_created_not_paid_and_independent_receipt_once(self):
        oid,p = self.order()
        r = self.lab.dispatch(self.token,oid,p)
        self.assertEqual(r.attempt.phase, AttemptPhase.OPERATION_BOUND)
        self.assertFalse(r.candidate.can_credit)
        self.assertEqual(self.count("durable_mock_create"),1)
        self.assertEqual(self.count("durable_create_attempt"),1)
        self.no_credit(oid)
        self.restart()
        repeat = self.lab.dispatch(self.token,oid,p)
        self.assertIsNone(repeat.candidate)
        self.assertEqual(repeat.attempt,r.attempt)
        self.assertEqual(self.count("durable_mock_create"),1)
        op = r.attempt.operation_id
        proof = BankReadback(oid,op,"synthetic-payment-one",200000,self.now,"approved",True)
        self.lab.set_fixture_observation(proof,"synthetic-approval-one")
        self.assertEqual(self.lab.reconcile(self.token,oid),"awaiting-fiscal")
        self.no_credit(oid)
        self.lab.set_fixture_receipt(FiscalReadback(oid,op,proof.payment_id,199999,"synthetic-receipt-one"))
        self.assertEqual(self.lab.reconcile(self.token,oid),"awaiting-fiscal")
        self.no_credit(oid)
        self.lab.set_fixture_receipt(FiscalReadback(oid,op,proof.payment_id,200000,"synthetic-receipt-one"))
        self.assertEqual(self.lab.reconcile(self.token,oid),"credited")
        self.restart()
        self.assertEqual(self.lab.reconcile(self.token,oid),"already-credited")
        self.assertEqual(self.count("payments"),1)

    def test_uncertain_results_never_resend(self):
        for result in ("timeout","http-error","malformed"):
            with self.subTest(result=result):
                token,_ = self.account(result.replace("-",""))
                oid,p = self.order(token)
                r = self.lab.dispatch(token,oid,p,outcome=result)
                self.assertEqual(r.attempt.phase,AttemptPhase.REVIEW)
                self.assertIsNone(r.candidate)
                self.no_credit(oid)
                total = self.count("durable_mock_create")
                self.restart()
                r = self.lab.dispatch(token,oid,p)
                self.assertEqual(r.attempt.phase,AttemptPhase.REVIEW)
                self.assertEqual(self.count("durable_mock_create"),total)
                with self.assertRaises(ValueError):
                    self.lab.ensure_operation(token,oid)
                self.now += ORDER_TTL + 1
                with self.assertRaises(ValueError):
                    self.lab.expire_uncreated(token,oid)
                self.now -= ORDER_TTL + 1

    def test_crash_boundaries(self):
        for fault,phase,count_delta in (
            ("before-dispatch-commit",AttemptPhase.RESERVED,0),
            ("after-dispatch-commit",AttemptPhase.DISPATCH_STARTED,0),
            ("after-fake-provider",AttemptPhase.DISPATCH_STARTED,1),
            ("before-finalize-commit",AttemptPhase.DISPATCH_STARTED,1),
            ("after-finalize-commit",AttemptPhase.OPERATION_BOUND,1),
        ):
            with self.subTest(fault=fault):
                token,_ = self.account(fault.replace("-",""))
                oid,p = self.order(token)
                before = self.count("durable_mock_create")
                with self.assertRaises(RuntimeError):
                    self.lab.dispatch(token,oid,p,fault=fault)
                self.restart()
                self.assertEqual(self.phase(oid),phase)
                self.assertEqual(self.count("durable_mock_create"),before+count_delta)
                r = self.lab.dispatch(token,oid,p)
                if phase is AttemptPhase.RESERVED:
                    self.assertEqual(r.attempt.phase,AttemptPhase.OPERATION_BOUND)
                    self.assertEqual(self.count("durable_mock_create"),before+1)
                else:
                    self.assertEqual(r.attempt.phase,phase)
                    self.assertIsNone(r.candidate)
                    self.assertEqual(self.count("durable_mock_create"),before+count_delta)
                self.no_credit(oid)

    def test_simultaneous_two_pinned_connections(self):
        oid,p = self.order()
        barrier = threading.Barrier(2)
        results,errors = [],[]
        def call():
            lab = DurableProviderBridge(self.handle,lambda:self.now)
            try:
                barrier.wait(timeout=5)
                results.append(lab.dispatch(self.token,oid,p))
            except BaseException as e:
                errors.append(e)
            finally:
                lab.close()
        threads=[threading.Thread(target=call) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(10)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors,[])
        self.assertEqual(len(results),2)
        self.assertEqual(sum(r.candidate is not None for r in results),1)
        self.assertEqual(self.count("durable_mock_create"),1)
        self.assertEqual(self.phase(oid),AttemptPhase.OPERATION_BOUND)
        self.no_credit(oid)

    def test_owner_and_digest_immutable(self):
        oid,p = self.order()
        for change in ({"amount_minor":100},{"consent_digest":"f"*64},{"receipt_email":"b@example.invalid"},
                       {"merchant_id":"200000000001098"},{"customer_code":"1234567ac"},{"ttl_minutes":29}):
            with self.subTest(change=change):
                with self.assertRaises(ProviderContractError):
                    self.lab.reserve(self.token,oid,replace(p,order=replace(p.order,**change)))
        with self.assertRaises(ValueError):
            self.lab.reserve(self.other,oid,p)
        self.assertEqual(self.count("durable_create_attempt"),0)
        self.lab.reserve(self.token,oid,p)
        with self.assertRaises(ProviderContractError):
            self.lab.dispatch(self.token,oid,replace(p,order=replace(p.order,purpose="changed")))
        self.assertEqual(self.phase(oid),AttemptPhase.RESERVED)
        self.assertEqual(self.count("durable_mock_create"),0)

    def test_no_legacy_bypass_even_after_reopen(self):
        oid,p = self.order()
        self.lab.reserve(self.token,oid,p)
        old = DurableSettlement(self.handle,lambda:self.now)
        try:
            with self.assertRaises(ValueError):old.ensure_operation(self.token,oid)
            self.now += ORDER_TTL + 1
            with self.assertRaises(ValueError):old.expire_uncreated(self.token,oid)
        finally:old.close()
        self.assertEqual(self.phase(oid),AttemptPhase.RESERVED)
        self.assertEqual(self.count("durable_mock_create"),0)

    def test_expired_before_dispatch_never_calls_fake(self):
        oid,p = self.order()
        self.lab.reserve(self.token,oid,p)
        self.now += ORDER_TTL
        with self.assertRaises(ValueError):self.lab.dispatch(self.token,oid,p)
        self.assertEqual(self.phase(oid),AttemptPhase.RESERVED)
        self.assertEqual(self.count("durable_mock_create"),0)

    def test_no_legacy_fixture_open_as_bridge(self):
        old = DurableSettlement.create(lambda:self.now)
        try:
            with self.assertRaises(ValueError):
                DurableProviderBridge(old.handle,lambda:self.now)
        finally:
            old.close()
            shutil.rmtree(Path(old.handle.path).parent)

    def test_fixture_gate_unchanged(self):
        oid,p = self.order()
        with patch.dict(os.environ,{"PAYMENT_TOCHKA_DURABLE_LAB":"0"}):
            with self.assertRaises(ValueError):self.lab.dispatch(self.token,oid,p)
        self.assertEqual(self.count("durable_create_attempt"),0)

    def test_abrupt_exit_before_and_after_fake_commit(self):
        for after in (False, True):
            with self.subTest(after_provider_commit=after):
                token,_ = self.account("exitafter" if after else "exitbefore")
                oid,p = self.order(token)
                count = self.count("durable_mock_create")
                pid = os.fork()
                if pid == 0:
                    try:
                        lab = DurableProviderBridge(self.handle,lambda:self.now)
                        original = lab._fake_create
                        def exit_during_fake(*args):
                            if after:
                                original(*args)
                            os._exit(37)
                        lab._fake_create = exit_during_fake
                        lab.dispatch(token,oid,p)
                    except BaseException:
                        os._exit(38)
                    os._exit(39)
                waited,status = os.waitpid(pid,0)
                self.assertEqual(waited,pid)
                self.assertEqual(os.waitstatus_to_exitcode(status),37)
                self.restart()
                self.assertEqual(self.phase(oid),AttemptPhase.DISPATCH_STARTED)
                self.assertEqual(self.count("durable_mock_create"),count+int(after))
                self.assertIsNone(self.lab.dispatch(token,oid,p).candidate)
                self.assertEqual(self.count("durable_mock_create"),count+int(after))
                self.no_credit(oid)

    def test_ambiguous_order_blocks_replacement_after_expiry(self):
        oid,p = self.order()
        self.lab.dispatch(self.token,oid,p,outcome="timeout")
        self.now += ORDER_TTL + 1
        self.restart()
        with self.assertRaises(ValueError):
            self.lab.accept(self.token,self.lab.quote(self.token),confirmed=True)
        self.assertEqual(self.count("durable_mock_create"),1)
        self.no_credit(oid)

    def test_wrong_operation_response_and_unapproved_link_never_bind(self):
        import json
        for wrong in ("operationId","paymentLink"):
            with self.subTest(wrong=wrong):
                token,_ = self.account(wrong)
                oid,p = self.order(token)
                original = self.lab._fake_create
                def altered(*args):
                    status,raw = original(*args)
                    data=json.loads(raw)
                    data["Data"][wrong] = ("synthetic-wrong-op" if wrong=="operationId"
                                           else "https://other.example.invalid/order")
                    return status,json.dumps(data).encode()
                with patch.object(self.lab,"_fake_create",side_effect=altered):
                    r=self.lab.dispatch(token,oid,p)
                self.assertEqual(r.attempt.phase,AttemptPhase.REVIEW)
                self.assertIsNone(r.candidate)
                self.assertIsNone(self.lab._bound(token,oid)[0]["operation_id"])
                self.no_credit(oid)
