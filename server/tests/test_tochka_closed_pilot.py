"""Synthetic ordinary registration + closed HTTP + real adapter, fake bank only."""
from dataclasses import replace
import json
import socket
import unittest
from unittest.mock import patch
from flask import Flask

import test_tochka_production_checkout as T
import test_tochka_checkout_quote as TQ
from admincenter import registration_acceptance as A
from admincenter import tochka_closed_pilot as B
from admincenter import tochka_checkout_quote as Q
from admincenter import tochka_purchase_reservation as R
from admincenter import tochka_checkout_routes as H
from admincenter import tochka_production_transport as L
from admincenter.web_auth import SESSION_COOKIE, csrf_for


class ClosedPilotTests(unittest.TestCase):
    def setUp(self):
        T.ProductionTests.setUp(self)
        deny = patch.object(socket.socket, "connect", side_effect=AssertionError("no network"))
        deny.start(); self.addCleanup(deny.stop)
    new_owner = T.ProductionTests.new_owner
    factory = T.ProductionTests.factory
    config = T.ProductionTests.config
    open = T.ProductionTests.open
    row = T.ProductionTests.row
    no_credit = T.ProductionTests.no_credit

    def setup_ordinary(self):
        token, firm, aid, _ = self.new_owner("buyer")
        email = "buyer@production-fixture.invalid"
        self.c.execute("UPDATE personal_accounts SET email=? WHERE id=?", (email, aid))
        self.created_at = self.c.execute("SELECT created_at FROM personal_accounts WHERE id=?", (aid,)).fetchone()[0]
        policy = A.Policy(True, "offer-v1", "1"*64, "consent-v1", "2"*64)
        self.c.execute(A.SCHEMA)
        self.c.execute("INSERT INTO registration_acceptance VALUES(?,?,?,?,?,?)",
                       (aid, policy.offer_version, policy.offer_sha256, policy.consent_version,
                        policy.consent_sha256, self.created_at))
        self.c.commit()
        self.c.execute("BEGIN IMMEDIATE"); Q.install_schema(self.c); self.c.commit()
        vals=dict(version=1,policy_id=T.T.POLICY,amount_minor=T.T.AMOUNT,
                  approval_ref="approved-fixture-shape",approved_at=self.now-20,
                  terms_version="terms-v1",terms_sha256="b"*64,
                  customer_code=T.T.CUSTOMER,merchant_id=T.T.MERCHANT,fiscal_evidence_digest=T.T.EVIDENCE,
                  tax_system="usn_income",vat_type="none",payment_object="service",payment_method="full_payment",
                  link_origins_json=json.dumps([T.ORIGIN]),purpose="30-day fixture",item_name="30-day fixture",payment_ttl=30)
        self.c.execute(f"INSERT INTO {Q.OFFER}("+",".join(vals)+") VALUES("+",".join("?" for _ in vals)+")",tuple(vals.values())); self.c.commit()
        self.q=Q.CheckoutQuotes(self.c)
        self.a=B.Admission(aid,firm,self.created_at,policy,"terms-v1","b"*64)
        self.token=token
        return token

    def app(self, admission=None, checkout=None):
        app=Flask(__name__,static_folder=None)
        app.testing=True
        pilot=B.register_fixture_pilot(app,quotes=self.q,admission=admission or self.a,
                                       now=lambda:self.clock,checkout=checkout)
        return app,pilot

    def post(self, app, path, body=None, token=None, headers=None):
        token=token or self.token
        c=app.test_client(); c.set_cookie(SESSION_COOKIE,token,domain="court.example.invalid",secure=True)
        hdr={"Origin":H.FIXTURE_ORIGIN,"X-Court-CSRF":csrf_for(token)}; hdr.update(headers or {})
        r=c.post(path,base_url=H.FIXTURE_ORIGIN,headers=hdr,json=body if body is not None else {})
        self.assertEqual(r.headers.get("Cache-Control"),"no-store")
        return r

    def scalar(self, table):
        return self.c.execute("SELECT count(*) FROM "+table).fetchone()[0]

    def accepted(self):
        self.setup_ordinary(); app,_=self.app()
        quote=self.post(app,B.QUOTE).get_json()["quote"]
        body={"quote":quote,"confirmed":True}
        self.assertEqual(self.post(app,B.ACCEPT,body).status_code,503) # no operator quote pin yet
        self.assertEqual(self.scalar("payment_orders"),0)
        a=replace(self.a,quote_id=quote["quote_id"]); app,_=self.app(a)
        accepted=self.post(app,B.ACCEPT,body)
        self.assertEqual(accepted.status_code,200,accepted.get_json())
        self.assertEqual(self.post(app,B.ACCEPT,body).get_json(),accepted.get_json())
        self.assertEqual(self.scalar("payment_orders"),1); self.assertEqual(self.scalar("payments"),0)
        pr=self.q.accept(self.token,quote,self.now,confirmed=True).prepared
        return a,body,pr

    def test_production_unconditionally_disabled(self):
        app=Flask(__name__,static_folder=None)
        for args in ({},{"enabled":True,"fiscal_mapping":"service"},{"enabled":True,"fiscal_mapping":"rid"}):
            with self.assertRaisesRegex(B.PilotUnavailable,"nonexclusive_license_fiscal_mapping_unapproved"):
                B.register_production_pilot(app,**args)
        self.assertEqual(app.test_client().post(B.QUOTE).status_code,404)

    def test_ordinary_policy_session_and_pin_only(self):
        self.setup_ordinary(); app,_=self.app()
        other,_,_,_=self.new_owner("other")
        self.assertEqual(self.post(app,B.QUOTE,token=other).status_code,503)
        for headers,status in (({"Origin":"https://wrong.invalid"},403),({"X-Court-CSRF":"wrong"},401),({"Authorization":"Bearer "+self.token},401)):
            self.assertEqual(self.post(app,B.QUOTE,headers=headers).status_code,status)
        self.c.execute("DELETE FROM registration_acceptance WHERE account_id=?",(self.a.account_id,)); self.c.commit()
        self.assertEqual(self.post(app,B.QUOTE).status_code,503)
        self.assertEqual(self.scalar(Q.QUOTE),0); self.assertEqual(self.scalar("payment_orders"),0)

    def test_accepted_order_then_bound_worker_one_post_and_credit(self):
        a,body,pr=self.accepted(); app,_=self.app(a)
        self.assertEqual(self.post(app,B.DISPATCH,body).status_code,503)
        self.assertEqual(self.posts,0)
        real=self.factory(pr); app,pilot=self.app(a,real)
        modified={"quote":{**body["quote"],"amount_minor":1},"confirmed":True}
        self.assertEqual(self.post(app,B.DISPATCH,modified).status_code,503)
        self.assertEqual(self.posts,0)
        response=self.post(app,B.DISPATCH,body)
        self.assertEqual(response.status_code,200,response.get_json())
        self.assertEqual(response.get_json(),{"state":"link_ready","link":T.ORIGIN+"/pay/one"})
        self.assertEqual(self.post(app,B.DISPATCH,body).get_json(),response.get_json())
        self.assertEqual(self.posts,1); self.assertEqual(self.scalar("payments"),0)
        with self.assertRaisesRegex(L.LiveTransportError,"financial_confirmation_required"):
            pilot.reconcile()
        self.paid=True
        # Operator worker reconstruction from canonical rows, not accepted object.
        self.clock+=700
        _,fresh=self.app(a,real)
        got=fresh.reconcile(); replay=fresh.reconcile()
        self.assertEqual(got.credited_until,replay.credited_until)
        self.assertEqual(self.scalar("payments"),1); self.assertEqual(self.posts,1)
        self.assertEqual(got.receipt_status,"not_observed")
        # No later/new quote is accepted in this closed pilot, including replay.
        self.assertEqual(self.scalar("payment_orders"),1)
        self.assertEqual(self.post(app,B.QUOTE).status_code,503)
        self.assertEqual(self.scalar(Q.QUOTE),1)

    def test_ambiguous_dispatch_does_not_repeat(self):
        a,body,pr=self.accepted(); self.lose_reply=True
        real=self.factory(pr); app,pilot=self.app(a,real)
        for _ in range(2):
            response=self.post(app,B.DISPATCH,body)
            self.assertEqual(response.status_code,200,response.get_json())
            self.assertEqual(response.get_json(),{"state":"held","link":None})
        self.assertEqual(self.posts,1); self.assertEqual(self.scalar("payments"),0)
        with self.assertRaisesRegex(L.LiveTransportError,"operation_not_bound"):
            pilot.reconcile()

    def test_owner_blocked_even_with_admission_and_registration_evidence(self):
        self.setup_ordinary(); app,_=self.app()
        TQ.CheckoutTests.complimentary(self,self.a.firm_id,self.a.account_id)
        self.assertEqual(self.post(app,B.QUOTE).status_code,503)
        self.assertEqual(self.scalar(Q.QUOTE),0); self.assertEqual(self.scalar("payment_orders"),0)

    def test_wrong_provider_identity_and_receipt_input_never_credit(self):
        a,body,pr=self.accepted(); real=self.factory(pr); app,pilot=self.app(a,real)
        self.assertEqual(self.post(app,B.DISPATCH,{**body,"receipt_issued":True}).status_code,400)
        self.assertEqual(self.posts,0)
        self.assertEqual(self.post(app,B.DISPATCH,body).status_code,200)
        self.paid=True; self.wrong_get=True
        with self.assertRaises((ValueError,)):
            pilot.reconcile()
        self.assertEqual(self.scalar("payments"),0); self.assertEqual(self.posts,1)

    def test_fixture_guard_rechecked(self):
        self.setup_ordinary(); app,_=self.app(); app.testing=False
        self.assertEqual(self.post(app,B.QUOTE).status_code,503)
        self.assertEqual(self.scalar(Q.QUOTE),0)


if __name__ == "__main__":
    unittest.main()
