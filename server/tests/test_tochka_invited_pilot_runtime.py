"""Synthetic actual HTTP login/lease and closed checkout; no bank/network."""
import base64,hashlib,hmac,json,secrets,unittest
from datetime import datetime,timezone
from unittest.mock import patch
from dataclasses import replace
from flask import Flask
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import registration_acceptance as A, invited_pilot_runtime as W, tochka_closed_pilot as B, tochka_checkout_quote as Q, tochka_checkout_routes as H, keys
from admincenter.web_auth import SESSION_COOKIE
import test_tochka_closed_pilot as F
import test_tochka_production_checkout as T

class RuntimeTests(unittest.TestCase):
    setUp=F.ClosedPilotTests.setUp
    factory=F.ClosedPilotTests.factory
    config=F.ClosedPilotTests.config
    open=F.ClosedPilotTests.open
    row=F.ClosedPilotTests.row
    scalar=F.ClosedPilotTests.scalar
    post=F.ClosedPilotTests.post
    def app(self,**kwargs):
        app=Flask(__name__,static_folder=None); app.testing=True
        svc,pilot=W.configure_fixture_runtime(app,storage=self.st,quotes=self.q,now=lambda:self.clock,**kwargs)
        return app,svc,pilot
    def test_native_signed_trial_and_paid_lease(self):
        self.c.execute("BEGIN IMMEDIATE"); Q.install_schema(self.c); self.c.commit()
        vals=dict(version=1,policy_id=T.T.POLICY,amount_minor=T.T.AMOUNT,approval_ref="approved-fixture-shape",approved_at=self.now-20,
            terms_version="terms-v1",terms_sha256="b"*64,customer_code=T.T.CUSTOMER,merchant_id=T.T.MERCHANT,fiscal_evidence_digest=T.T.EVIDENCE,
            tax_system="usn_income",vat_type="none",payment_object="service",payment_method="full_payment",
            link_origins_json=json.dumps([T.ORIGIN]),purpose="30-day fixture",item_name="30-day fixture",payment_ttl=30)
        self.c.execute(f"INSERT INTO {Q.OFFER}("+",".join(vals)+") VALUES("+",".join("?" for _ in vals)+")",tuple(vals.values())); self.c.commit()
        self.q=Q.CheckoutQuotes(self.c)
        offer=b"fixture-only license terms"; consent=b"fixture-only separate consent"
        policy=A.Policy(True,"offer-v1",hashlib.sha256(offer).hexdigest(),"consent-v1",hashlib.sha256(consent).hexdigest())
        acceptance={name:{"accepted":True,"version":getattr(policy,name+"_version"),"sha256":getattr(policy,name+"_sha256")} for name in ("offer","consent")}
        email="buyer@production-fixture.invalid"; password="fictional buyer password"; device="fixture-device-1234567"
        fp=lambda e:hmac.new(b"fixture-only-key",e.encode(),hashlib.sha256).hexdigest()
        reg=dict(policy=policy,offer_bytes=offer,consent_bytes=consent,fingerprint=fp,expected_digest=fp(email),expires_at=self.now+3600)
        sent=[]; app,svc,_=self.app(registration=reg,mailer=lambda *args:sent.append(args)); c=app.test_client()
        def native(client,path,body,token=None):
            headers={"Origin":H.FIXTURE_ORIGIN}
            if token: headers["Authorization"]="Bearer "+token
            return client.post(path,base_url=H.FIXTURE_ORIGIN,headers=headers,json=body)
        self.assertEqual(native(c,"/api/account/register",{"email":"uninvited@example.invalid","acceptance":acceptance}).status_code,202); self.assertEqual(sent,[])
        self.assertEqual(native(c,"/api/account/register",{"email":email,"acceptance":acceptance}).status_code,202)
        self.assertEqual(native(c,"/api/account/verify",{"token":sent[0][2],"password":password,"acceptance":acceptance}).status_code,200)
        user=svc._account(email); self.assertEqual(user["trial_until"],self.now+7*86400)
        key=Ed25519PrivateKey.from_private_bytes(secrets.token_bytes(32))
        def signed(response,phase,end,token):
            self.assertEqual(response.status_code,200); value=response.get_json()
            self.assertEqual(value["state"],"active"); self.assertEqual(value["display_entitlement"]["phase"],phase)
            blob=json.loads(value["license"]); payload=blob["payload"]
            key.public_key().verify(base64.b64decode(blob["sig"]),keys.canonical(payload))
            self.assertEqual(payload["install_id"],device); self.assertEqual(payload["session_tag"],hashlib.sha256(token.encode()).hexdigest())
            self.assertEqual(payload["paid_until"],datetime.fromtimestamp(end,timezone.utc).strftime("%Y-%m-%d %H:%M:%S")); self.assertLessEqual(payload["lease_until"],payload["paid_until"])
        with patch.object(keys,"load_private",lambda:key):
            login=native(c,"/api/account/desktop/login",{"email":email,"password":password,"install_id":device})
            desktop=login.get_json()["token"]; signed(login,"trial",self.now+7*86400,desktop)
            a=B.Admission(user["id"],user["firm_id"],user["created_at"],policy,"terms-v1","b"*64)
            qapp,_,_=self.app(admission=a); bc=qapp.test_client()
            self.assertEqual(native(bc,"/api/account/browser/login",{"email":email,"password":password}).status_code,200)
            self.token=bc.get_cookie(SESSION_COOKIE,domain="court.example.invalid").value
            quote=self.post(qapp,B.QUOTE).get_json()["quote"]; a=replace(a,quote_id=quote["quote_id"]); body={"quote":quote,"confirmed":True}
            qapp,_,_=self.app(admission=a); first=self.post(qapp,B.ACCEPT,body); self.assertEqual(first.status_code,200); self.assertEqual(self.post(qapp,B.ACCEPT,body).get_json(),first.get_json())
            pr=self.q.accept(self.token,quote,self.now,confirmed=True).prepared; adapter=self.factory(pr)
            qapp,_,pilot=self.app(admission=a,checkout=adapter); bc=qapp.test_client()
            self.assertEqual(self.post(qapp,B.DISPATCH,body).status_code,200); self.assertEqual(self.post(qapp,B.DISPATCH,body).status_code,200)
            self.assertEqual(self.posts,1); self.assertEqual(self.scalar("payments"),0)
            self.paid=True; self.clock=self.now+1; result=pilot.reconcile(); self.assertEqual(result.credited_until,pilot.reconcile().credited_until)
            for _ in range(2): signed(native(bc,"/api/account/desktop/lease",{"install_id":device},desktop),"paid",self.clock+30*86400,desktop)
            self.assertEqual(self.posts,1); self.assertEqual(self.scalar("payments"),1)
            self.assertEqual(native(bc,"/api/account/desktop/lease",{"install_id":"wrong-device-12345"},desktop).status_code,403)
            self.assertEqual(native(bc,"/api/account/autorenew",{"enabled":True}).status_code,404)
            self.assertEqual(native(bc,"/api/account/register",{"email":"other@example.invalid"}).status_code,404)
            qapp.testing=False; self.assertEqual(native(bc,"/api/account/desktop/lease",{"install_id":device},desktop).status_code,404)
        with self.assertRaises(W.PilotRuntimeUnavailable): W.create_production_pilot(enabled=True)

if __name__=="__main__": unittest.main()
