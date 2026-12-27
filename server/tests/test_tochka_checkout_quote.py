"""Real canonical temporary SQLite checkout, fictional trusted authority only."""
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import os,json,sqlite3,tempfile,threading,unittest,uuid
from unittest.mock import patch

from admincenter.accounts import ACCOUNT_SCHEMA,_token
from admincenter.storage import Storage
from admincenter import tochka_purchase_reservation as R
from admincenter import tochka_checkout_quote as Q
from admincenter import owner_complimentary as Owner
from admincenter.tochka_provider_contract import AttemptPhase

CUSTOMER="Fict00001"
MERCHANT="200000000009991"
ORIGIN="https://pay.example.invalid"


def iso(now):
    return datetime.fromtimestamp(now,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ,{"COURTMON_LICENSE_MODE":"production"},clear=True)
        env.start();self.addCleanup(env.stop)
        self.now=1800000000
        self.temp=tempfile.TemporaryDirectory(prefix="cm-checkout-test-")
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)/"canonical.sqlite"
        self.st=Storage(self.path);self.addCleanup(self.st.close_current)
        self.c=self.st.conn
        self.c.executescript(ACCOUNT_SCHEMA)
        self.c.execute("INSERT INTO tariff_price_versions VALUES(1,200000,'RUB',30,?,?,?)",
                       ("policy-v1",iso(self.now-10),iso(self.now-10)))
        self.c.commit()
        self.c.execute("BEGIN IMMEDIATE");R.install_schema(self.c);self.c.commit()
        self.assertFalse(R._has_table(self.c,Q.OFFER))
        self.c.execute("BEGIN IMMEDIATE");Q.install_schema(self.c);self.c.rollback()
        self.assertFalse(R._has_table(self.c,Q.OFFER))
        self.c.execute("BEGIN IMMEDIATE");Q.install_schema(self.c);self.c.commit()
        self.q=Q.CheckoutQuotes(self.c)

    def offer(self,version=1,minor=200000,approved=None,**changes):
        # Fictional trusted authority only: source module has no mint method.
        values=dict(version=version,policy_id=f"policy-v{version}",amount_minor=minor,
            approval_ref=f"owner-approved-fixture-v{version}",approved_at=self.now-20 if approved is None else approved,
            terms_version=f"purchase-offer-v{version}",terms_sha256=str(version)*64,
            customer_code=CUSTOMER,merchant_id=MERCHANT,fiscal_evidence_digest="a"*64,
            tax_system="usn_income",vat_type="none",payment_object="service",payment_method="full_payment",
            link_origins_json=json.dumps([ORIGIN]),purpose="Access for thirty days",item_name="Access service",payment_ttl=30)
        values.update(changes)
        try:
            self.c.execute(f"INSERT INTO {Q.OFFER}("+",".join(values)+") VALUES("+",".join("?" for _ in values)+")",
                           tuple(values.values()))
            self.c.commit()
        except BaseException:self.c.rollback();raise

    def owner(self,name="buyer",age=5):
        firm=self.st.create_firm("temporary fixture",days=0)
        token=uuid.uuid4().hex+"x"*11
        aid=self.c.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?)",
                           (name+"@example.invalid","fictional",firm,self.now-age,self.now-age+7*86400)).lastrowid
        self.c.execute("INSERT INTO account_sessions(token_hash,account_id,kind,expires_at) VALUES(?,?,'web',?)",
                       (_token(token),aid,self.now+4*3600));self.c.commit()
        return token,firm,aid

    def complimentary(self,firm,aid):
        # Fictional ledger fixture, installed explicitly. Simulate an existing
        # verified owner binding through the canonical helper; this is not a
        # registration or grant-creation route and is not production data.
        row=self.c.execute("SELECT email,created_at FROM personal_accounts WHERE id=?",
                           (aid,)).fetchone()
        fp=Owner.fingerprint(row["email"],b"fixture-only-secret"*2)
        self.c.execute("BEGIN IMMEDIATE")
        try:
            Owner.install_schema(self.c)
            Owner.authorize_locked(self.c,email_fingerprint=fp,
                authorization_ref="fixture-owner",now=row["created_at"])
            self.assertTrue(Owner.bind_verified_registration_locked(self.c,
                email_fingerprint=fp,account_id=aid,firm_id=firm,
                created_at=row["created_at"],now=row["created_at"]))
            self.c.commit()
        except BaseException:
            self.c.rollback()
            raise

    def _accepted_bound_queue_fixture(self):
        from admincenter.tochka_signal_queue import SignalQueue, install_schema
        self.offer()
        token,firm,aid=self.owner()
        accepted=self.q.accept(token,self.q.quote(token,self.now),self.now,confirmed=True)
        self.c.execute("BEGIN")
        install_schema(self.c,enabled=True)
        self.c.commit()
        queue=SignalQueue(self.c,enabled=True)
        return token,accepted,queue

    def _bound_queue_fixture(self,token,accepted):
        reservation=R.PurchaseReservations(self.c)
        reservation.reserve(accepted.prepared,token,self.now)
        claim=reservation.claim(accepted.prepared,token,self.now)
        data=accepted.prepared.body()["Data"]
        data.pop("saveCard")
        data.update(status="CREATED",operationId="fixture-operation",
                    paymentLink=ORIGIN+"/order/fixture-operation")
        result=reservation.finalize(accepted.prepared,claim,self.now,http_status=200,
                                    raw=json.dumps({"Data":data},ensure_ascii=False).encode())
        self.assertEqual(result.phase,AttemptPhase.OPERATION_BOUND)

    def test_real_writer_identity_and_resolver_binding(self):
        from admincenter.tochka_pilot_order_resolver import resolve_bound_and_enroll
        from admincenter.tochka_signal_queue import QueueError
        token,accepted,queue=self._accepted_bound_queue_fixture()
        self.assertRegex(accepted.order_id,r"^order-[0-9a-f]{32}$")
        args=(queue,self.q,accepted.order_id,accepted.prepared.request_digest,self.now)
        with self.assertRaises(QueueError): resolve_bound_and_enroll(*args)
        with self.assertRaises(QueueError): resolve_bound_and_enroll(*args,enabled=True)
        self._bound_queue_fixture(token,accepted)
        self.assertEqual(resolve_bound_and_enroll(*args,enabled=True),accepted.prepared)
        self.assertEqual(resolve_bound_and_enroll(*args,enabled=True),accepted.prepared)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tochka_signal_queue").fetchone()[0],1)
        self.assertTrue(queue.signal(accepted.order_id,self.now))
        self.assertEqual(queue.claim(self.now).order_id,accepted.order_id)
        self.no_credit(accepted)

    def test_resolver_wrong_digest_and_no_prebound_enrollment(self):
        from admincenter.tochka_pilot_order_resolver import resolve_bound_and_enroll
        from admincenter.tochka_signal_queue import QueueError
        token,accepted,queue=self._accepted_bound_queue_fixture()
        self._bound_queue_fixture(token,accepted)
        with self.assertRaises(QueueError):
            resolve_bound_and_enroll(queue,self.q,accepted.order_id,"f"*64,self.now,enabled=True)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM tochka_signal_queue").fetchone()[0],0)
        self.no_credit(accepted)

    def test_complimentary_owner_cannot_create_quote(self):
        self.offer()
        token,firm,aid=self.owner()
        self.complimentary(firm,aid)
        with self.assertRaisesRegex(Q.CheckoutError,"complimentary_access_active"):
            self.q.quote(token,self.now)
        for table in (Q.QUOTE,Q.ACCEPT,R.AUTH,R.ATTEMPT,"payment_orders",
                      "payment_order_tariff_snapshots","payments"):
            self.assertEqual(self.count(table),0)

    def test_complimentary_grant_rechecked_at_accept(self):
        self.offer()
        token,firm,aid=self.owner()
        quote=self.q.quote(token,self.now)
        self.complimentary(firm,aid)
        with self.assertRaisesRegex(Q.CheckoutError,"complimentary_access_active"):
            self.q.accept(token,quote,self.now,confirmed=True)
        self.assertEqual(self.count(Q.QUOTE),1)
        for table in (Q.ACCEPT,R.AUTH,R.ATTEMPT,"payment_orders",
                      "payment_order_tariff_snapshots","payments"):
            self.assertEqual(self.count(table),0)

    def test_complimentary_owner_retains_immutable_prior_acceptance(self):
        self.offer()
        token,firm,aid=self.owner()
        quote=self.q.quote(token,self.now)
        accepted=self.q.accept(token,quote,self.now,confirmed=True)
        self.complimentary(firm,aid)
        self.assertEqual(self.q.accept(token,quote,self.now,confirmed=True),accepted)
        with self.assertRaisesRegex(Q.CheckoutError,"complimentary_access_active"):
            self.q.quote(token,self.now)
        for table in (Q.QUOTE,Q.ACCEPT,R.AUTH,"payment_orders",
                      "payment_order_tariff_snapshots"):
            self.assertEqual(self.count(table),1)
        self.assertEqual(self.count(R.ATTEMPT),0)
        self.no_credit(accepted)

    def count(self,table):
        assert table in ("payments","payment_orders","payment_order_tariff_snapshots",Q.QUOTE,Q.ACCEPT,R.AUTH,R.ATTEMPT)
        return self.c.execute("SELECT COUNT(*) FROM "+table).fetchone()[0]

    def no_credit(self,accepted=None):
        self.assertEqual(self.count("payments"),0)
        if accepted:
            order=self.st.payment_order(accepted.order_id)
            self.assertIsNone(order["credited_until"]);self.assertIsNone(order["provider_payment_id"])
            self.assertIsNone(order["provider_status"])

    def connection(self):
        c=sqlite3.connect(self.path,timeout=10)
        c.row_factory=sqlite3.Row;c.execute("PRAGMA foreign_keys=ON")
        return c

    def test_missing_approved_authority_denies_quote_without_default(self):
        token,_,_=self.owner()
        with self.assertRaises(Q.CheckoutError):self.q.quote(token,self.now)
        self.assertEqual(self.count(Q.QUOTE),0)
        self.assertEqual(self.count("payment_orders"),0)

    def test_bad_fiscal_offer_denies_before_quote(self):
        token,_,_=self.owner()
        self.offer(payment_method="full_prepayment")
        with self.assertRaises(Q.CheckoutError):self.q.quote(token,self.now)
        self.assertEqual(self.count(Q.QUOTE),0)

    def test_initial_exact_manual_purchase_and_reservation_binding(self):
        self.offer()
        token,firm,_=self.owner()
        quote=self.q.quote(token,self.now)
        self.assertEqual(quote["amount_minor"],200000)
        self.assertEqual(quote["period_days"],30)
        self.assertEqual(quote["terms_version"],"purchase-offer-v1")
        self.assertEqual(quote["terms_sha256"],"1"*64)
        self.assertTrue(quote["manual"]);self.assertFalse(quote["auto_renew"])
        self.assertEqual(quote["payment_method"],"sbp")
        self.assertEqual(self.q.quote(token,self.now),quote)
        accept=self.q.accept(token,quote,self.now,confirmed=True)
        self.assertEqual(self.q.accept(token,quote,self.now,confirmed=True),accept)
        order=self.st.payment_order(accept.order_id)
        self.assertEqual(tuple(order[k] for k in ("firm_id","provider","shop_id","amount","currency","period_days","mode","save_method","method_fingerprint")),
                         (firm,"tochka",MERCHANT,"2000.00","RUB",30,"manual",0,""))
        bound=self.c.execute("SELECT * FROM valid_versioned_order_tariffs WHERE order_id=?",(accept.order_id,)).fetchone()
        authority=self.c.execute(f"SELECT * FROM {R.AUTH} WHERE order_id=?",(accept.order_id,)).fetchone()
        evidence=self.c.execute(f"SELECT * FROM {Q.ACCEPT} WHERE order_id=?",(accept.order_id,)).fetchone()
        self.assertEqual((bound["consent_digest"],authority["consent_digest"],evidence["consent_digest"]),
                         (accept.prepared.order.consent_digest,)*3)
        self.assertEqual(authority["request_digest"],accept.prepared.request_digest)
        self.assertEqual(authority["quote_id"],quote["quote_id"])
        self.assertEqual(self.count("payment_orders"),1)
        self.assertEqual(self.count(Q.ACCEPT),1)
        self.assertEqual(self.count(R.AUTH),1)
        self.assertEqual(self.count(R.ATTEMPT),0)
        reservation=R.PurchaseReservations(self.c)
        self.assertEqual(reservation.reserve(accept.prepared,token,self.now).phase,AttemptPhase.RESERVED)
        self.assertIsNotNone(reservation.claim(accept.prepared,token,self.now))
        self.no_credit(accept)

    def test_expired_trial_and_paid_period_still_can_buy(self):
        self.offer()
        for name,age in (("trialexpired",8*86400),("longexpired",60*86400)):
            token,_,_=self.owner(name,age)
            quote=self.q.quote(token,self.now)
            accepted=self.q.accept(token,quote,self.now,confirmed=True)
            self.assertEqual(accepted.amount_minor,200000)
            self.no_credit(accepted)

    def test_expired_previously_paid_subscription_is_renewable_without_new_credit(self):
        self.offer();token,firm,_=self.owner('oldpaid',60*86400)
        until=iso(self.now-86400)
        self.c.execute("UPDATE firms SET paid_until=? WHERE id=?",(until,firm))
        self.c.execute("INSERT INTO payments(firm_id,provider,ext_id,amount,period_days,received_at,new_paid_until) VALUES(?,?,?,?,?,?,?)",
                       (firm,'fixture-historical','old-paid','2000.00',30,iso(self.now-31*86400),until))
        self.c.commit()
        accepted=self.q.accept(token,self.q.quote(token,self.now),self.now,confirmed=True)
        self.assertEqual(self.count('payments'),1)
        self.assertEqual(self.st.firm(firm)['paid_until'],until)
        self.assertIsNone(self.st.payment_order(accepted.order_id)['credited_until'])

    def test_rate_limit_and_review_block_new_quote(self):
        self.offer();token,firm,_=self.owner()
        for i in range(5):
            self.c.execute("INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,period_days,mode,provider_status,created_at) VALUES(?,?,'yookassa','fixture','2000.00','RUB',30,'manual','canceled',?)",(f'old-{i}',firm,iso(self.now-10)))
        self.c.commit()
        with self.assertRaises(Q.CheckoutError):self.q.quote(token,self.now)
        self.assertEqual(self.count(Q.QUOTE),0)

    def test_exact_echo_confirmation_wrong_owner_revoke_disable_expiry(self):
        self.offer();token,firm,_=self.owner()
        other,_,_=self.owner("other")
        quote=self.q.quote(token,self.now)
        for change in ({"amount_minor":"200000"},{"amount_minor":1},{"period_days":7},
                       {"terms_sha256":"f"*64},{"terms_version":"wrong"},{"manual":1},
                       {"auto_renew":True},{"payment_method":"card"},{"extra":True}):
            with self.subTest(change=change):
                with self.assertRaises(Q.CheckoutError):self.q.accept(token,{**quote,**change},self.now,confirmed=True)
        with self.assertRaises(Q.CheckoutError):self.q.accept(token,quote,self.now,confirmed=1)
        with self.assertRaises(Q.CheckoutError):self.q.accept(other,quote,self.now,confirmed=True)
        with self.assertRaises(Q.CheckoutError):self.q.accept(token,quote,self.now+Q.QUOTE_TTL,confirmed=True)
        self.c.execute("UPDATE account_sessions SET revoked_at=? WHERE token_hash=?",(self.now,_token(token)));self.c.commit()
        with self.assertRaises(Q.CheckoutError):self.q.accept(token,quote,self.now,confirmed=True)
        self.c.execute("UPDATE account_sessions SET revoked_at=NULL WHERE token_hash=?",(_token(token),))
        self.c.execute("UPDATE firms SET status='inactive' WHERE id=?",(firm,));self.c.commit()
        with self.assertRaises(Q.CheckoutError):self.q.accept(token,quote,self.now,confirmed=True)
        self.assertEqual(self.count("payment_orders"),0)

    def test_approved_tariff_change_preserves_accepted_quote_and_rejects_stale(self):
        self.offer()
        t1,_,_=self.owner("first");t2,_,_=self.owner("second")
        old=self.q.quote(t1,self.now);stale=self.q.quote(t2,self.now)
        accepted=self.q.accept(t1,old,self.now,confirmed=True)
        self.c.execute("INSERT INTO tariff_price_versions VALUES(2,250037,'RUB',30,?,?,?)",
                       ("policy-v2",iso(self.now+1),iso(self.now+2)));self.c.commit()
        self.now+=2
        with self.assertRaises(Q.CheckoutError):self.q.quote(t2,self.now) # current offer missing
        self.offer(2,250037,approved=self.now-1)
        with self.assertRaises(Q.CheckoutError):self.q.accept(t2,stale,self.now,confirmed=True)
        self.assertEqual(self.q.accept(t1,old,self.now,confirmed=True),accepted)
        new=self.q.quote(t2,self.now)
        self.assertEqual(new["amount_minor"],250037);self.assertEqual(new["terms_version"],"purchase-offer-v2")
        a2=self.q.accept(t2,new,self.now,confirmed=True)
        self.assertEqual(self.st.payment_order(a2.order_id)["amount"],"2500.37")
        self.assertEqual(self.st.payment_order(accepted.order_id)["amount"],"2000.00")
        self.no_credit(accepted);self.no_credit(a2)

    def test_every_insert_rollback_and_retry_single_order(self):
        self.offer();token,_,_=self.owner();quote=self.q.quote(token,self.now)
        for table in ("payment_orders","payment_order_tariff_snapshots",R.AUTH,Q.ACCEPT):
            with self.subTest(table=table):
                self.c.execute(f"CREATE TRIGGER fixture_abort BEFORE INSERT ON {table} BEGIN SELECT RAISE(ABORT,'fixture crash'); END")
                self.c.commit()
                with self.assertRaises(sqlite3.IntegrityError):self.q.accept(token,quote,self.now,confirmed=True)
                for target in ("payment_orders","payment_order_tariff_snapshots",R.AUTH,Q.ACCEPT):
                    self.assertEqual(self.count(target),0)
                self.c.execute("DROP TRIGGER fixture_abort");self.c.commit()
        accepted=self.q.accept(token,quote,self.now,confirmed=True)
        self.assertEqual(self.count("payment_orders"),1);self.no_credit(accepted)

    def test_concurrent_quote_accept_commits_once(self):
        self.offer();token,_,_=self.owner()
        quote=self.q.quote(token,self.now)
        barrier=threading.Barrier(2);results=[];errors=[]
        def run():
            c=self.connection()
            try:
                lab=Q.CheckoutQuotes(c);barrier.wait(timeout=5)
                results.append(lab.accept(token,quote,self.now,confirmed=True))
            except BaseException as e:errors.append(e)
            finally:c.close()
        threads=[threading.Thread(target=run) for _ in range(2)]
        for t in threads:t.start()
        for t in threads:t.join(10)
        self.assertFalse(any(t.is_alive() for t in threads));self.assertEqual(errors,[])
        self.assertEqual(len(results),2);self.assertEqual(results[0],results[1])
        self.assertEqual(self.count("payment_orders"),1);self.assertEqual(self.count(Q.ACCEPT),1)
        self.no_credit(results[0])

    @unittest.skipUnless(hasattr(os,"fork"),"native POSIX abrupt exit")
    def test_abrupt_exit_after_accept_commit_replay_same_order(self):
        self.offer();token,_,_=self.owner();quote=self.q.quote(token,self.now)
        pid=os.fork()
        if pid==0:
            try:
                c=self.connection();Q.CheckoutQuotes(c).accept(token,quote,self.now,confirmed=True)
                os._exit(37)
            except BaseException:os._exit(38)
        _,status=os.waitpid(pid,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),37)
        order=self.c.execute("SELECT order_id FROM payment_orders").fetchone()[0]
        accepted=self.q.accept(token,quote,self.now,confirmed=True)
        self.assertEqual(accepted.order_id,order);self.assertEqual(self.count("payment_orders"),1)
        self.no_credit(accepted)

    def test_ambiguous_prior_blocks_checkout_even_with_canceled_status(self):
        self.offer();token,_,_=self.owner();quote=self.q.quote(token,self.now)
        accepted=self.q.accept(token,quote,self.now,confirmed=True)
        r=R.PurchaseReservations(self.c)
        r.reserve(accepted.prepared,token,self.now)
        claim=r.claim(accepted.prepared,token,self.now)
        self.assertEqual(r.finalize(accepted.prepared,claim,self.now).phase,AttemptPhase.REVIEW)
        self.c.execute("UPDATE payment_orders SET provider_status='canceled' WHERE order_id=?",(accepted.order_id,));self.c.commit()
        with self.assertRaises(Q.CheckoutError):self.q.quote(token,self.now)
        self.assertEqual(self.q.accept(token,quote,self.now,confirmed=True),accepted)
        self.assertEqual(self.count("payment_orders"),1)

    def test_immutable_authority_quote_acceptance_or_replace(self):
        self.offer();token,_,_=self.owner();quote=self.q.quote(token,self.now)
        accepted=self.q.accept(token,quote,self.now,confirmed=True)
        for table in (Q.OFFER,Q.QUOTE,Q.ACCEPT):
            with self.subTest(table=table):
                with self.assertRaises(sqlite3.IntegrityError):self.c.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM {table}")
                self.c.rollback()
                with self.assertRaises(sqlite3.IntegrityError):self.c.execute(f"DELETE FROM {table}")
                self.c.rollback()
        self.no_credit(accepted)

    def test_expired_session_prune_not_blocked_by_quote_or_accept(self):
        self.offer();token,_,_=self.owner();quote=self.q.quote(token,self.now)
        accepted=self.q.accept(token,quote,self.now,confirmed=True)
        self.c.execute("DELETE FROM account_sessions WHERE expires_at<=?",(self.now+4*3600,));self.c.commit()
        with self.assertRaises(Q.CheckoutError):self.q.accept(token,quote,self.now+4*3600,confirmed=True)
        self.assertEqual(self.count("payment_orders"),1)
        self.no_credit(accepted)
