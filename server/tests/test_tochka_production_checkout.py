"""Production-shaped code tested solely with fake HTTP and fixture SQLite.

Private paths/time/credential reader are patched in tests only. No runtime
test-environment toggle, no actual credentials or provider requests.
"""
import json
import uuid
import unittest
from unittest.mock import patch
from admincenter.accounts import _token
from admincenter import tochka_production_transport as L
from admincenter import tochka_production_checkout as C
from admincenter import tochka_provider_contract as P
from admincenter import tochka_purchase_reservation as R
from admincenter import tochka_contract as TC
from admincenter import tochka_checkout_quote as Q
from admincenter import tochka_settlement_kernel as K
import test_tochka_purchase_reservation as T
import test_tochka_canonical_settlement_rehearsal as S

ORIGIN="https://not-configured-pay.courtmonitor.ru"  # fictional shape, never visited


def raw(value):
    return json.dumps(value,ensure_ascii=False).encode()


class HTTPReply:
    def __init__(self,url,data):
        self.url=url;self.data=raw(data);self.status=200
        self.headers={"Content-Type":"application/json","Content-Length":str(len(self.data))}
        self.pos=0
    def __enter__(self):return self
    def __exit__(self,*args):return False
    def geturl(self):return self.url
    def read1(self,n):
        out=self.data[self.pos:self.pos+n];self.pos+=len(out);return out


class ProductionTests(unittest.TestCase):
    def setUp(self):
        T.ReservationTests.setUp(self)
        self.clock=self.now
        p=patch.object(L,"time",lambda:self.clock);p.start();self.addCleanup(p.stop)
        p=patch.object(L,"_DB",self.path);p.start();self.addCleanup(p.stop)
        self.posts=0;self.gets=0;self.created=None;self.paid=False;self.lose_reply=False
        self.wrong_get=False
    new_owner=T.ReservationTests.new_owner
    insert_authorization=T.ReservationTests.insert_authorization
    no_credit=T.ReservationTests.no_credit
    row=T.ReservationTests.row
    def seed(self):
        token,firm,aid,_=self.new_owner("buyer")
        email="buyer@production-fixture.invalid"
        self.c.execute("UPDATE personal_accounts SET email=? WHERE id=?",(email,aid));self.c.commit()
        self.c.execute("BEGIN IMMEDIATE");Q.install_schema(self.c);self.c.commit()
        values=dict(version=1,policy_id=T.POLICY,amount_minor=T.AMOUNT,
            approval_ref="approved-fixture-shape",approved_at=self.now-20,
            terms_version="terms-v1",terms_sha256="b"*64,
            customer_code=T.CUSTOMER,merchant_id=T.MERCHANT,fiscal_evidence_digest=T.EVIDENCE,
            tax_system="usn_income",vat_type="none",payment_object="service",payment_method="full_payment",
            link_origins_json=json.dumps([ORIGIN]),purpose="30-day access",item_name="30-day access",payment_ttl=30)
        self.c.execute(f"INSERT INTO {Q.OFFER}("+",".join(values)+") VALUES("+",".join("?" for _ in values)+")",tuple(values.values()));self.c.commit()
        quotes=Q.CheckoutQuotes(self.c)
        quote=quotes.quote(token,self.now)
        pr=quotes.accept(token,quote,self.now,confirmed=True).prepared
        return pr,token,firm
    def config(self,pr):
        m=dict(enabled=False,api_base=TC.LIVE,customer_code=T.CUSTOMER,merchant_id=T.MERCHANT,
            seller_inn="1234567890",seller_kpp="123456789",policy_id=T.POLICY,policy_evidence_digest=T.EVIDENCE,
            terms_version="terms-v1",terms_sha256="b"*64,approval_ref="approved-fixture-shape",
            tariff_version=1,amount_minor=T.AMOUNT,period_days=30,currency="RUB",payment_mode="manual_sbp",
            auto_renew=False,receipt_delivery="bank",tax_system="usn_income",vat_type="none",
            payment_object="service",payment_method="full_payment",payment_link_origins=[ORIGIN],
            payment_ttl_minutes=30,credential_name="tochka-jwt")
        return dict(mode="single_order_pilot",metadata=m,metadata_sha256=L._digest(L._canonical(m)),
            approval_ref=m["approval_ref"],rotation_confirmed=True,approved_order_id=pr.order.order_id,
            approved_request_digest=pr.request_digest,approved_until=self.now+600,ca_sha256=L._digest(b"fixture-ca"),
            database_path=str(self.path))
    def factory(self,pr):
        self.pr=pr;cfg=self.config(pr)
        def read(path,*,maximum,root_owned):
            if path==L._CONFIG:return raw(cfg)
            if path==L._CA:return b"fixture-ca"
            if path==L._CREDENTIAL:return b"fictional.jwt.value"
            raise AssertionError("unknown path")
        for p in (patch.object(L,"_protected_read",read),patch.object(TC,"_scoped_ca_bundle",lambda pem:pem),
                  patch.object(TC,"_direct_opener",lambda pem:self)):
            p.start();self.addCleanup(p.stop)
        transport=L.ProductionTransport.from_protected_pilot(enabled=True)
        self.c.execute("BEGIN IMMEDIATE");C.install_pilot_schema(self.c,transport=transport);self.c.commit()
        return C.ProductionCheckout(self.c,transport=transport)
    def open(self,request,timeout):
        self.assertEqual(timeout,TC.REQUEST_TIMEOUT)
        self.assertEqual(request.get_header("Authorization"),"Bearer fictional.jwt.value")
        method,url=request.get_method(),request.full_url
        if url==TC.LIVE+TC.CUSTOMERS and method=="GET":
            out={"Data":{"Customer":[{"customerCode":T.CUSTOMER,"customerType":"Business","taxCode":"1234567890","kpp":"123456789"}]},"Links":{},"Meta":{}}
        elif url==TC.LIVE+TC.RETAILERS and method=="GET":
            out={"Data":{"Retailer":[{"merchantId":T.MERCHANT,"url":"https://courtmonitor.ru","status":"REG","isActive":True,"paymentModes":["sbp"],"cashbox":"digitalKassaTochka"}]},"Links":{},"Meta":{}}
        elif url==TC.LIVE+P.CREATE_PATH and method=="POST":
            self.posts+=1
            self.assertEqual(json.loads(request.data),self.pr.body())
            self.assertEqual(self.row(self.pr)["phase"],"possibly_sent")
            out=self.pr.body()["Data"]
            for key in ("merchantId","paymentLinkId","preAuthorization","ttl","taxSystemCode","saveCard"):out.pop(key)
            out.update(operationId="pilot-fixture-op",paymentLink=ORIGIN+"/pay/one")
            self.created=out.copy()
            if self.lose_reply:
                # The fake bank has already created the actual operation and
                # link; only HTTP response is lost. No second POST allowed.
                raise TimeoutError("fixture response lost")
            out={"Data":out}
        elif url.startswith(TC.LIVE+TC.PAYMENTS+"?") and method=="GET":
            from urllib.parse import urlsplit,parse_qs
            params=parse_qs(urlsplit(url).query)
            self.assertEqual(params["customerCode"],[T.CUSTOMER])
            self.assertEqual(params["page"],["1"])
            self.assertEqual(params["perPage"],["50"])
            self.assertNotIn("status",params)
            self.assertIsNotNone(self.created)
            out={"Data":{"Operation":[{"customerCode":T.CUSTOMER,"merchantId":T.MERCHANT,
              "paymentLinkId":self.pr.order.order_id,"operationId":"pilot-fixture-op",
              "paymentLink":ORIGIN+"/pay/one","amount":"2000.00","createdAt":S.utc(self.now),
              "status":"CREATED","Order":[]}]},"Meta":{"totalPages":1},"Links":{}}
        elif url==TC.LIVE+TC.PAYMENTS+"/pilot-fixture-op" and method=="GET":
            self.gets+=1
            self.assertIsNotNone(self.created)
            out={"customerCode":T.CUSTOMER,"merchantId":T.MERCHANT,"paymentLinkId":self.pr.order.order_id,
                 "operationId":"pilot-fixture-op","paymentLink":ORIGIN+"/pay/one",
                 "amount":"2000.00","status":"CREATED","createdAt":S.utc(self.now),"Order":[]}
            if self.wrong_get:out["paymentLinkId"]="wrong"
            if self.paid:
                out.update(status="APPROVED",paymentType="sbp",paymentMode=["sbp"],preAuthorization=False,
                    paymentId="fixture-paid",transactionId="fixture-transaction",paidAt=S.utc(self.now+1),
                    Order=[{"orderId":"fixture-approval","type":"approval","amount":"2000.00","time":S.utc(self.now+1)}])
            return HTTPReply(url,{"Data":{"Operation":[out]}})
        else:
            raise AssertionError("unexpected outbound request")
        return HTTPReply(url,out)
    def test_default_off(self):
        with self.assertRaises(P.ProductionProviderDisabled):L.ProductionTransport()
        with self.assertRaises(P.ProductionProviderDisabled):L.ProductionTransport.from_protected_pilot()
        with self.assertRaises(P.ProductionProviderDisabled):C.ProductionCheckout(self.c)
        self.assertEqual((self.posts,self.gets),(0,0))
    def test_actual_production_shaped_approved_credit_once(self):
        pr,token,firm=self.seed();checkout=self.factory(pr)
        candidate=checkout.dispatch(pr,token)
        self.assertIsNotNone(candidate)
        self.assertEqual((self.posts,self.gets),(1,1))
        self.assertEqual(checkout.dispatch(pr,token),candidate)
        self.assertEqual((self.posts,self.gets),(1,1))
        self.no_credit(pr)
        self.paid=True;self.clock=self.now+1
        result=checkout.reconcile(pr)
        self.assertEqual(result.state,"settled");self.assertEqual(result.receipt_status,"not_observed")
        self.assertEqual(result.credited_until,T.iso(self.now+1+30*86400))
        self.clock+=1
        self.assertEqual(checkout.reconcile(pr).state,"settled_replay")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM "+K.PRODUCTION_EVIDENCE).fetchone()[0],1)
        self.assertEqual(self.posts,1)
    def test_provider_created_but_response_lost_never_retry(self):
        pr,token,firm=self.seed();checkout=self.factory(pr);self.lose_reply=True
        self.assertIsNone(checkout.dispatch(pr,token))
        self.assertIsNotNone(self.created)   # actual fake provider operation persisted
        self.assertEqual(self.row(pr)["phase"],"needs_review")
        self.assertIsNone(checkout.dispatch(pr,token))
        self.assertEqual((self.posts,self.gets),(1,0))
        # A new quote/order cannot provide another payable link while the
        # original canonical order remains unresolved.
        with self.assertRaisesRegex(Q.CheckoutError,"unresolved_order"):
            Q.CheckoutQuotes(self.c).quote(token,self.now+1)
        original=checkout.review_original(pr)
        self.assertEqual(original.operation_id,"pilot-fixture-op")
        self.assertEqual(original.status,"CREATED")
        self.assertFalse(original.replacement_permitted)
        self.assertEqual(self.row(pr)["phase"],"needs_review")
        self.assertIsNone(checkout.dispatch(pr,token))
        self.assertEqual((self.posts,self.gets),(1,1))
        self.no_credit(pr)
    def test_wrong_get_identity_no_link_or_credit(self):
        pr,token,firm=self.seed();checkout=self.factory(pr);self.wrong_get=True
        self.assertIsNone(checkout.dispatch(pr,token))
        self.assertEqual(self.row(pr)["phase"],"needs_review")
        self.assertEqual((self.posts,self.gets),(1,1))
        self.assertIsNone(checkout.dispatch(pr,token));self.assertEqual(self.posts,1)
        self.no_credit(pr)
    def test_expired_pilot_never_new_dispatch_but_confirmed_payment_reconciles(self):
        pr,token,firm=self.seed();checkout=self.factory(pr)
        self.assertIsNotNone(checkout.dispatch(pr,token))
        self.clock=self.now+601;self.paid=True
        result=checkout.reconcile(pr)
        self.assertEqual(result.state,"settled")
        self.assertEqual(self.posts,1)
    def test_low_level_arbitrary_method_and_unbound_claim_rejected(self):
        pr,token,firm=self.seed();checkout=self.factory(pr)
        for method,path,body in (("GET","/arbitrary",None),("POST",P.CREATE_PATH,b"{}"),
                                 ("DELETE",P.CREATE_PATH,None)):
            with self.assertRaises(L.LiveTransportError):
                checkout.transport._http(pr,method=method,path=path,body=body,
                    claim_digest="a"*64,reservations=checkout.r)
        self.assertEqual((self.posts,self.gets),(0,0))
        self.no_credit(pr)
    def test_manifest_mismatch_and_sandbox_credentials_fail_closed(self):
        pr,token,firm=self.seed();cfg=self.config(pr);cfg["rotation_confirmed"]=False
        with patch.object(L,"_protected_read",lambda *a,**k:raw(cfg)):
            with self.assertRaises(L.LiveTransportError):
                L.ProductionTransport.from_protected_pilot(enabled=True)
        for value in (b"sandbox.jwt.token",b"not-a-token"):
            with patch.object(L,"_protected_read",lambda *a,**k:value):
                with self.assertRaises(L.LiveTransportError):L._secret()
        self.assertEqual((self.posts,self.gets),(0,0))
    def test_production_settlement_cannot_accept_unsealed_candidate(self):
        pr,token,firm=self.seed();checkout=self.factory(pr)
        self.c.execute("BEGIN IMMEDIATE")
        try:
            with self.assertRaises(K.KernelError):
                K.commit_credit(self.c,checkout.r,K.PRODUCTION_EVIDENCE,None,None,None,
                                S.S._moment(self.now),self.now,prepared=pr)
        finally:self.c.rollback()
        self.no_credit(pr)
    def test_digest_alone_cannot_redispatch_after_lost_claim_return(self):
        pr,token,firm=self.seed();checkout=self.factory(pr)
        checkout.r.reserve(pr,token,self.now)
        claim=checkout.r.claim(pr,token,self.now)
        digest=self.row(pr)["claim_digest"]
        self.assertIsNotNone(claim)
        # New process/object with only persisted digest cannot send POST.
        restarted=L.ProductionTransport.from_protected_pilot(enabled=True)
        with self.assertRaisesRegex(L.LiveTransportError,"dispatch_claim_required"):
            restarted._request(pr,method="POST",claim_digest=digest,reservations=checkout.r)
        self.assertEqual(self.posts,0)
        self.assertIsNone(checkout.dispatch(pr,token))
        self.assertEqual(self.posts,0)
        self.no_credit(pr)
