"""Synthetic composition only; never actual transport or data."""
import json
import unittest
from dataclasses import replace
from admincenter import tochka_checkout_composition as C
from admincenter import tochka_provider_contract as P
from admincenter import tochka_canonical_settlement_rehearsal as S
import test_tochka_canonical_settlement_rehearsal as T


class CompositionTests(unittest.TestCase):
    def setUp(self):
        T.SettlementTests.setUp(self)
    seed=T.SettlementTests.seed
    created=T.SettlementTests.created
    row=T.SettlementTests.row
    no_credit=T.SettlementTests.no_credit
    new_owner=T.SettlementTests.new_owner
    connection=T.SettlementTests.connection
    insert_authorization=T.SettlementTests.insert_authorization
    def packets(self,pr):
        post=json.loads(self.created(pr,"op-compose"))["Data"]
        # The exact documented required POST fields, status uses schema default.
        for key in ("merchantId","paymentLinkId","status","ttl","preAuthorization","taxSystemCode"):
            post.pop(key)
        for key in ("vatType","paymentMethod","paymentObject","measure"):
            post["Items"][0].pop(key)
        o=pr.order
        get={"customerCode":o.customer_code,"operationId":"op-compose",
             "amount":"2000.00","paymentLink":post["paymentLink"],"status":"CREATED",
             "Order":[],"createdAt":T.utc(self.now),
             "merchantId":o.merchant_id,"paymentLinkId":o.order_id}
        paid=dict(get,status="APPROVED",paymentMode=["sbp"],paymentType="sbp",preAuthorization=False,
            paymentId="pay-compose",transactionId="tx-compose",paidAt=T.utc(self.now+1),
            Order=[{"orderId":"approval-compose","type":"approval","amount":"2000.00","time":T.utc(self.now+1)}])
        return post,get,paid
    def factory(self,post,get,paid):
        encode=lambda x:json.dumps(x,ensure_ascii=False).encode()
        transport=C.ScriptedFixtureTransport(post=encode({"Data":post}),
            pending_get=encode({"Data":{"Operation":[get]}}),
            approved_get=encode({"Data":{"Operation":[paid]}}))
        return transport,C.CheckoutComposition(self.c,transport,enabled=True,fixture=True)
    def test_default_off_and_source_only_authority(self):
        pr,token,_,_=self.seed(); post,get,paid=self.packets(pr)
        t,c=self.factory(post,get,paid)
        with self.assertRaises(P.ProductionProviderDisabled):
            C.CheckoutComposition(self.c,t)
        with self.assertRaises(P.ProductionProviderDisabled):
            C.CheckoutComposition(self.c,object(),enabled=True,fixture=True)
        self.assertEqual(t.post_count,0)
        self.no_credit(pr)
    def test_create_get_then_owner_link_and_settlement_once(self):
        pr,token,_,_=self.seed();post,get,paid=self.packets(pr);t,c=self.factory(post,get,paid)
        link=c.create_fixture(pr,token,self.now)
        self.assertIsNotNone(link);self.assertEqual(link.operation_id,"op-compose")
        self.assertEqual((t.post_count,t.get_count),(1,1))
        self.assertEqual(c.create_fixture(pr,token,self.now),link)
        self.assertEqual((t.post_count,t.get_count),(1,1))
        # Existing link is still readable after the shorter dispatch window.
        self.assertEqual(c.create_fixture(pr,token,self.now+601),link)
        self.assertEqual((t.post_count,t.get_count),(1,1))
        self.no_credit(pr)
        result=c.settle_fixture(pr,self.now+602)
        self.assertEqual(result.state,"settled_fixture")
        self.assertEqual(result.receipt_status,"not_observed")
        self.assertEqual(c.settle_fixture(pr,self.now+603).state,"settled_replay")
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM payments").fetchone()[0],1)
        self.assertEqual(t.post_count,1)
    def test_no_get_identity_or_conflict_never_exposes_link_or_retries(self):
        for i, key in enumerate(("merchantId","paymentLinkId","paymentLink","status","createdAt","Order")):
            pr,token,_,_=self.seed("case-"+str(i));post,get,paid=self.packets(pr)
            if key in ("merchantId","paymentLinkId"):
                get.pop(key)
            elif key=="paymentLink":
                get[key]="https://pay.example.invalid/wrong"
            elif key=="status":
                get[key]="APPROVED"
            elif key=="createdAt":
                get[key]=T.utc(self.now-1)
            else:
                get[key]=[{"orderId":"refund","type":"refund","amount":"2000.00","time":T.utc(self.now)}]
            t,c=self.factory(post,get,paid)
            with self.subTest(key=key):
                self.assertIsNone(c.create_fixture(pr,token,self.now))
                self.assertIsNone(c.create_fixture(pr,token,self.now))
                self.assertEqual((t.post_count,t.get_count),(1,1))
                self.assertEqual(self.row(pr)["phase"],"needs_review")
                self.no_credit(pr)
    def test_post_identity_can_be_used_if_get_optional_missing(self):
        pr,token,_,_=self.seed();post,get,paid=self.packets(pr)
        for k in ("merchantId","paymentLinkId"):
            post[k]=get.pop(k)
        t,c=self.factory(post,get,paid)
        self.assertIsNotNone(c.create_fixture(pr,token,self.now))
        self.no_credit(pr)
    def test_app_expiry_unchanged_when_bank_ttl_optional(self):
        pr,token,_,_=self.seed();post,get,paid=self.packets(pr);t,c=self.factory(post,get,paid)
        self.assertIsNotNone(c.create_fixture(pr,token,self.now))
        self.assertIsNone(c.r.readback_link(pr,token,self.now+pr.order.ttl_minutes*60))
        self.assertEqual((t.post_count,t.get_count),(1,1))
        self.no_credit(pr)

    def test_conflicting_post_get_identity_is_rejected(self):
        pr,token,_,_=self.seed();post,get,paid=self.packets(pr)
        post["merchantId"]=get["merchantId"]
        get["merchantId"]="200000000009992"
        t,c=self.factory(post,get,paid)
        self.assertIsNone(c.create_fixture(pr,token,self.now))
        self.assertEqual(self.row(pr)["phase"],"needs_review")
        self.no_credit(pr)
    def test_typed_response_wrong_path_digest_source_rejected(self):
        pr,token,_,_=self.seed();post,get,paid=self.packets(pr)
        t,c=self.factory(post,get,paid)
        response=C.FixtureDirectResponse("POST",pr.endpoint_path,pr.request_digest,
            "a"*64,200,b"{}")
        for changed in (replace(response,method="GET"),replace(response,path="/wrong"),
                        replace(response,claim_digest="b"*64),
                        replace(response,request_digest="b"*64),
                        replace(response,source="browser"),replace(response,status=True)):
            with self.assertRaises(P.ProviderContractError):
                c._verify(changed,method="POST",path=pr.endpoint_path,prepared=pr,claim_digest="a"*64)
        self.assertEqual(t.post_count,0)
        self.no_credit(pr)
