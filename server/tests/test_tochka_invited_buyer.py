"""One invited buyer: actual account challenge/verification + canonical fake bank."""
import hashlib,hmac,json
from datetime import datetime,timezone
from dataclasses import replace
import unittest
from flask import Flask
from admincenter.accounts import Accounts,AuthError
from admincenter import registration_acceptance as A
from admincenter import public_registration_gate as G
from admincenter import tochka_closed_pilot as B
from admincenter import tochka_checkout_quote as Q
from admincenter import tochka_production_transport as L
import test_tochka_closed_pilot as F
import test_tochka_production_checkout as T
import test_tochka_checkout_quote as TQ


class InvitedBuyerTests(unittest.TestCase):
    setUp=F.ClosedPilotTests.setUp
    new_owner=F.ClosedPilotTests.new_owner
    factory=F.ClosedPilotTests.factory
    config=F.ClosedPilotTests.config
    open=F.ClosedPilotTests.open
    row=F.ClosedPilotTests.row
    app=F.ClosedPilotTests.app
    post=F.ClosedPilotTests.post
    scalar=F.ClosedPilotTests.scalar

    def test_expired_invite_and_public_fallback_denied(self):
        svc=Accounts(self.st,clock=lambda:self.clock)
        offer=b"fixture offer"; consent=b"fixture consent"
        policy=A.Policy(True,"offer-v1",hashlib.sha256(offer).hexdigest(),"consent-v1",hashlib.sha256(consent).hexdigest())
        acceptance={name:{"accepted":True,"version":getattr(policy,name+"_version"),"sha256":getattr(policy,name+"_sha256")} for name in ("offer","consent")}
        buyer="buyer@production-fixture.invalid"
        fp=lambda email:hmac.new(b"fixture-only-key",email.encode(),hashlib.sha256).hexdigest()
        svc.configure_invited_ordinary_registration(policy,offer_bytes=offer,consent_bytes=consent,
                    fingerprint=fp,expected_digest=fp(buyer),expires_at=self.now+10)
        _,token=svc.challenge(buyer,"register","fixture-ip",acceptance=acceptance)
        reopened=Accounts(self.st,clock=lambda:self.clock)
        with self.assertRaisesRegex(ValueError,"must not become public"):
            reopened.configure_ordinary_registration(policy,offer_bytes=offer,consent_bytes=consent)
        self.clock+=11
        with self.assertRaises(AuthError):
            svc.complete_challenge(token,"fictional test password","register","fixture-ip",acceptance=acceptance)
        self.assertIsNone(svc.challenge(buyer,"register","fixture-ip",acceptance=acceptance))
        self.assertEqual(self.scalar("personal_accounts"),0)
        self.assertIsNone(svc.db.execute("SELECT consumed_account FROM ordinary_pilot_invite").fetchone()[0])

    def test_invite_verification_expired_trial_paid_once_owner_unchanged(self):
        _,owner_firm,owner_id,_=self.new_owner("owner")
        TQ.CheckoutTests.complimentary(self,owner_firm,owner_id)
        svc=Accounts(self.st,clock=lambda:self.clock)
        owner=svc.db.execute("SELECT * FROM personal_accounts WHERE id=?",(owner_id,)).fetchone()
        self.assertEqual(self.st.personal_entitlement(owner_firm,datetime.fromtimestamp(self.clock,timezone.utc).replace(tzinfo=None))["subscription_kind"],"complimentary")
        offer=b"synthetic license offer"; consent=b"synthetic separate consent"
        policy=A.Policy(True,"offer-v1",hashlib.sha256(offer).hexdigest(),"consent-v1",hashlib.sha256(consent).hexdigest())
        acceptance={name:{"accepted":True,"version":getattr(policy,name+"_version"),"sha256":getattr(policy,name+"_sha256")} for name in ("offer","consent")}
        buyer="buyer@production-fixture.invalid"
        fingerprint=lambda email:hmac.new(b"fixture-only-key",email.encode(),hashlib.sha256).hexdigest()
        expires=self.now+3600
        svc.configure_invited_ordinary_registration(policy,offer_bytes=offer,consent_bytes=consent,
                    fingerprint=fingerprint,expected_digest=fingerprint(buyer),expires_at=expires)
        self.assertIsNone(svc.challenge("uninvited@example.invalid","register","fixture-ip",acceptance=acceptance))
        self.assertEqual(self.scalar("account_challenges"),0)
        self.assertIsNone(svc.challenge(owner["email"],"register","fixture-ip",acceptance=acceptance))
        with self.assertRaises(AuthError): svc.challenge(buyer,"register","fixture-ip",acceptance=None)
        email,token=svc.challenge(buyer,"register","fixture-ip",acceptance=acceptance)
        self.assertEqual(email,buyer); self.assertEqual(self.scalar("personal_accounts"),1)
        self.assertEqual(svc.complete_challenge(token,"fictional test password","register","fixture-ip",acceptance=acceptance),None)
        user=svc._account(buyer)
        self.assertEqual(user["trial_until"],self.now+7*86400)
        self.assertEqual(self.st.personal_entitlement(user["firm_id"],datetime.fromtimestamp(self.clock,timezone.utc).replace(tzinfo=None))["subscription_kind"],"trial")
        self.assertEqual(svc.db.execute("SELECT consumed_account FROM ordinary_pilot_invite").fetchone()[0],user["id"])
        with self.assertRaises(AuthError): svc.complete_challenge(token,"fictional test password","register","fixture-ip",acceptance=acceptance)
        self.assertIsNone(svc.challenge(buyer,"register","fixture-ip",acceptance=acceptance))
        self.assertIsNone(svc.challenge("uninvited@example.invalid","register","fixture-ip",acceptance=acceptance))
        # New service instance cannot replace invitation; after restart same
        # invitation remains consumed. No ordinary public signup is enabled.
        resumed=Accounts(self.st,clock=lambda:self.clock)
        with self.assertRaises(ValueError):
            resumed.configure_invited_ordinary_registration(policy,offer_bytes=offer,consent_bytes=consent,
                fingerprint=fingerprint,expected_digest=fingerprint("uninvited@example.invalid"),expires_at=expires)
        resumed.configure_invited_ordinary_registration(policy,offer_bytes=offer,consent_bytes=consent,
                fingerprint=fingerprint,expected_digest=fingerprint(buyer),expires_at=expires)
        self.assertIsNone(resumed.challenge(buyer,"register","fixture-ip",acceptance=acceptance))
        # Expired seven-day trial remains eligible for a manual single order.
        self.clock+=8*86400; self.now=self.clock
        self.assertFalse(self.st.personal_entitlement(user["firm_id"],datetime.fromtimestamp(self.clock,timezone.utc).replace(tzinfo=None))["active"])
        self.token,locked=svc.login(buyer,"fictional test password","fixture-ip")
        self.assertTrue(self.token and not locked)
        self.c.execute("BEGIN IMMEDIATE"); Q.install_schema(self.c); self.c.commit()
        vals=dict(version=1,policy_id=T.T.POLICY,amount_minor=T.T.AMOUNT,
                  approval_ref="approved-fixture-shape",approved_at=self.now-8*86400-20,
                  terms_version="terms-v1",terms_sha256="b"*64,
                  customer_code=T.T.CUSTOMER,merchant_id=T.T.MERCHANT,fiscal_evidence_digest=T.T.EVIDENCE,
                  tax_system="usn_income",vat_type="none",payment_object="service",payment_method="full_payment",
                  link_origins_json=json.dumps([T.ORIGIN]),purpose="30-day fixture",item_name="30-day fixture",payment_ttl=30)
        self.c.execute(f"INSERT INTO {Q.OFFER}("+",".join(vals)+") VALUES("+",".join("?" for _ in vals)+")",tuple(vals.values())); self.c.commit()
        self.q=Q.CheckoutQuotes(self.c)
        self.a=B.Admission(user["id"],user["firm_id"],user["created_at"],policy,"terms-v1","b"*64)
        app,_=self.app(); quote=self.post(app,B.QUOTE).get_json()["quote"]
        a=replace(self.a,quote_id=quote["quote_id"]); app,_=self.app(a)
        body={"quote":quote,"confirmed":True}
        first=self.post(app,B.ACCEPT,body); self.assertEqual(first.status_code,200,first.get_json())
        self.assertEqual(self.post(app,B.ACCEPT,body).get_json(),first.get_json())
        pr=self.q.accept(self.token,quote,self.now,confirmed=True).prepared
        adapter=self.factory(pr); app,pilot=self.app(a,adapter)
        self.assertEqual(self.post(app,B.DISPATCH,body).status_code,200)
        self.assertEqual(self.post(app,B.DISPATCH,body).status_code,200)
        self.assertEqual(self.posts,1); self.assertEqual(self.scalar("payments"),0)
        with self.assertRaises(L.LiveTransportError): pilot.reconcile()
        # Public stage cannot open merely because a quote/link exists.
        public_app=Flask(__name__,static_folder=None); public_app.testing=True
        public_service=Accounts(self.st,clock=lambda:self.clock)
        approved=G.Approval(True,first.get_json()["order_id"],"fixture-pilot-review","fixture-public-review",policy)
        with self.assertRaises((G.PublicRegistrationUnavailable,ValueError)):
            G.configure_fixture_public_signup(public_app,service=public_service,quotes=self.q,
                approval=approved,offer_bytes=offer,consent_bytes=consent)
        self.assertIsNone(public_service.registration_policy_preview())
        self.paid=True; self.clock=self.now+1; result=pilot.reconcile(); replay=pilot.reconcile()
        self.assertEqual(result.credited_until,replay.credited_until)
        self.assertEqual(result.credited_until,datetime.fromtimestamp(self.clock+30*86400,timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
        profile=self.st.personal_entitlement(user["firm_id"],datetime.fromtimestamp(self.clock,timezone.utc).replace(tzinfo=None))
        self.assertTrue(profile["active"]); self.assertEqual(profile["subscription_kind"],"paid")
        self.assertEqual(self.scalar("payments"),1)
        self.assertEqual(self.st.personal_entitlement(owner_firm,datetime.fromtimestamp(self.clock,timezone.utc).replace(tzinfo=None))["subscription_kind"],"complimentary")
        self.assertEqual(svc.db.execute("SELECT count(*) FROM payments WHERE firm_id=?",(owner_firm,)).fetchone()[0],0)
        for bad in (G.Approval(),replace(approved,public_release_ref=approved.pilot_acceptance_ref),
                    replace(approved,pilot_order_id="wrong-order")):
            with self.assertRaises((G.PublicRegistrationUnavailable,ValueError)):
                G.configure_fixture_public_signup(public_app,service=public_service,quotes=self.q,
                    approval=bad,offer_bytes=offer,consent_bytes=consent)
            self.assertIsNone(public_service.registration_policy_preview())
        with self.assertRaises(A.AcceptanceError):
            G.configure_fixture_public_signup(public_app,service=public_service,quotes=self.q,
                approval=approved,offer_bytes=b"changed document",consent_bytes=consent)
        with self.assertRaises(G.PublicRegistrationUnavailable):
            G.register_production_public_signup(public_app,approval=approved)
        G.configure_fixture_public_signup(public_app,service=public_service,quotes=self.q,
                approval=approved,offer_bytes=offer,consent_bytes=consent)
        self.assertIsNotNone(public_service.registration_policy_preview())
        # Invite and owner-only stage remain restricted; public registration
        # does not create owner/payment authority or another trial for same email.
        self.assertIsNone(svc.challenge("new-public@example.invalid","register","fixture-ip",acceptance=acceptance))
        owner_only=Accounts(self.st,clock=lambda:self.clock,owner_enrollment_restricted=True)
        self.assertIsNone(owner_only.challenge("new-public@example.invalid","register","fixture-ip",acceptance=acceptance))
        new_email="new-public@example.invalid"
        _,new_token=public_service.challenge(new_email,"register","public-fixture-ip",acceptance=acceptance)
        public_service.complete_challenge(new_token,"fictional public password","register","public-fixture-ip",acceptance=acceptance)
        new=public_service._account(new_email)
        self.assertEqual(new["trial_until"],self.clock+7*86400)
        self.assertIsNone(public_service.challenge(new_email,"register","public-fixture-ip",acceptance=acceptance))
        self.assertEqual(self.scalar("payments"),1)
        self.assertEqual(self.st.personal_entitlement(owner_firm,datetime.fromtimestamp(self.clock,timezone.utc).replace(tzinfo=None))["subscription_kind"],"complimentary")
        # Disable the fixture before verification: no public signup leaks.
        _,late=public_service.challenge("late-public@example.invalid","register","public-fixture-ip",acceptance=acceptance)
        public_app.testing=False
        self.assertIsNone(public_service.registration_policy_preview())
        with self.assertRaises(AuthError):
            public_service.complete_challenge(late,"fictional public password","register","public-fixture-ip",acceptance=acceptance)
        self.assertIsNone(public_service._account("late-public@example.invalid"))


if __name__=="__main__": unittest.main()
