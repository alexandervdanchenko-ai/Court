"""Network-free direct WSGI fixture tests. No credentials, real records or sockets."""
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from admincenter.tochka_contract import PUBLIC_KEY, ExpectedOrder, TochkaError
from admincenter.tochka_webhook_fixture import (
    ApprovedKey, KeyRing, FixtureConfig, FixtureReadback, FixtureWebhook, fingerprint, PATH,
)
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
import base64

def b64(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=")
def number(n):
    return b64(n.to_bytes((n.bit_length()+7)//8,"big")).decode()
def enc(o):
    return b64(json.dumps(o,separators=(",",":")).encode())
def jwk(key):
    p=key.public_key().public_numbers()
    return {"kty":"RSA","n":number(p.n),"e":number(p.e)}

class WebhookFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.second=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        cls.public=jwk(cls.key)
        cls.other=jwk(cls.second)
    def setUp(self):
        self.expected=ExpectedOrder("1234567ab","200000000001097","synthetic-order","synthetic-op",200000)
        e=self.expected
        self.payload={"customerCode":e.customer_code,"merchantId":e.merchant_id,
                      "operationId":e.operation_id,"paymentLinkId":e.order_id,
                      "amount":"2000.00","status":"APPROVED","paymentType":"sbp",
                      "webhookType":"acquiringInternetPayment"}
        self.get={"Data":{"Operation":[{**self.payload,"paymentId":"synthetic-payment",
                  "transactionId":"synthetic-transaction","createdAt":"2026-12-25T10:00:00Z",
                  "paidAt":"2026-12-25T10:01:00Z","paymentMode":["sbp"],
                  "Order":[{"type":"approval","orderId":"synthetic-approval","amount":"2000.00",
                            "time":"2026-12-25T10:01:00Z"}]}]}}
        self.pin=self.makepin(self.public,10,200)
        self.config=FixtureConfig(True,e,KeyRing((self.pin,)))
        self.readback=FixtureReadback(e,json.dumps(self.get).encode())
        self.app=FixtureWebhook(self.config,self.readback,now=100)
    def makepin(self,key,start,end):
        return ApprovedKey(json.dumps(key),fingerprint(key),PUBLIC_KEY,start,end)
    def token(self,payload=None,key=None,header=None):
        msg=enc({"alg":"RS256"} if header is None else header)+b"."+enc(self.payload if payload is None else payload)
        sig=(self.key if key is None else key).sign(msg,padding.PKCS1v15(),hashes.SHA256())
        return msg+b"."+b64(sig)
    def call(self,body=None,app=None,**overrides):
        body=self.token() if body is None else body
        env={"PATH_INFO":PATH,"REQUEST_METHOD":"POST","wsgi.url_scheme":"https",
             "HTTP_HOST":"fixture.invalid","CONTENT_LENGTH":str(len(body)),
             "CONTENT_TYPE":"text/plain","wsgi.input":io.BytesIO(body),**overrides}
        started=[]
        out=(self.app if app is None else app)(env,lambda status,headers:started.append((status,headers)))
        self.assertEqual(len(started),1)
        self.assertEqual(b"".join(out),b"")
        self.assertEqual(dict(started[0][1]),{"Content-Type":"text/plain","Content-Length":"0","Cache-Control":"no-store"})
        return int(started[0][0].split()[0])
    def test_default_and_invalid_configuration_closed(self):
        for cfg in (FixtureConfig(),replace(self.config,enabled=1),
                    replace(self.config,expected=replace(self.expected,order_id="real-looking")),
                    replace(self.config,ring=None)):
            self.assertEqual(self.call(app=FixtureWebhook(cfg,self.readback,now=100)),404)
        self.assertEqual(self.readback.calls,0)
    def test_missing_and_mismatched_independent_get_closed(self):
        self.assertEqual(self.call(app=FixtureWebhook(self.config,now=100)),404)
        other=FixtureReadback(replace(self.expected,order_id="synthetic-other"),b"{}")
        self.assertEqual(self.call(app=FixtureWebhook(self.config,other,now=100)),404)
    def test_wrong_path_host_scheme_query_mount_closed(self):
        for k,v in (("PATH_INFO",PATH+"/"),("HTTP_HOST","other.invalid"),("wsgi.url_scheme","http"),
                    ("QUERY_STRING","token=private"),("SCRIPT_NAME","/prefix")):
            self.assertEqual(self.call(**{k:v}),404)
        self.assertEqual(self.readback.calls,0)
    def test_body_method_and_size_strict(self):
        for k,v,code in (("REQUEST_METHOD","GET",405),("CONTENT_TYPE","application/json",415),
                         ("CONTENT_LENGTH","-1",400),("CONTENT_LENGTH","32769",413),
                         ("CONTENT_LENGTH","0001",400),("CONTENT_LENGTH","9999",400),
                         ("HTTP_TRANSFER_ENCODING","chunked",400),("HTTP_CONTENT_ENCODING","gzip",400)):
            self.assertEqual(self.call(**{k:v}),code)
        self.assertEqual(self.readback.calls,0)
    def test_valid_jwt_reconciles_using_independent_fixture(self):
        self.assertEqual(self.call(),200)
        self.assertEqual(self.readback.calls,1)
    def test_duplicate_reconciles_again_not_permanent_ack(self):
        raw=self.token()
        self.assertEqual(self.call(raw),200)
        self.assertEqual(self.call(raw),200)
        self.assertEqual(self.readback.calls,2)
    def test_inflight_retry_without_ack(self):
        self.app._lock.acquire()
        try:
            self.assertEqual(self.call(),503)
            self.assertEqual(self.readback.calls,0)
        finally:
            self.app._lock.release()
        self.assertEqual(self.call(),200)
    def test_invalid_signature_key_and_header_never_reads_get(self):
        for raw in (b"not.jwt",self.token(key=self.second),
                    self.token(header={"alg":"HS256"}),
                    self.token(header={"alg":"RS256","jku":"https://bad.invalid"}),
                    self.token(header={"alg":"RS256","kid":"unknown"})):
            self.assertEqual(self.call(raw),400)
        self.assertEqual(self.readback.calls,0)
    def test_wrong_order_amount_customer_method_never_credits(self):
        for k,v in (("customerCode","wrong"),("amount","1"),("paymentLinkId","other"),
                    ("merchantId","200000000001098"),("operationId","synthetic-other")):
            self.assertEqual(self.call(self.token({**self.payload,k:v})),400)
        self.assertEqual(self.readback.calls,0)
        for k,v in (("paymentType","digitalRuble"),("status","AUTHORIZED")):
            self.assertEqual(self.call(self.token({**self.payload,k:v})),409)
        self.assertEqual(self.readback.calls,2)
    def test_valid_notice_does_not_replace_get(self):
        for data in ({}, {"Data":{"Operation":[{**self.get["Data"]["Operation"][0],"status":"REFUNDED"}]}},
                     {"Data":{"Operation":[{**self.get["Data"]["Operation"][0],"paymentLinkId":"other"}]}}):
            rb=FixtureReadback(self.expected,json.dumps(data).encode())
            self.assertEqual(self.call(app=FixtureWebhook(self.config,rb,now=100)),503)
            self.assertEqual(rb.calls,1)
    def test_pin_mismatch_bad_provenance_and_private_key_closed(self):
        for pin in (replace(self.pin,approved_thumbprint="0"*64),
                    replace(self.pin,provenance_url=PUBLIC_KEY+"?redirect=1"),
                    replace(self.pin,public_json=json.dumps({**self.public,"d":"AQAB"}))):
            self.assertEqual(self.call(app=FixtureWebhook(replace(self.config,ring=KeyRing((pin,))),self.readback,now=100)),404)
    def test_expiry_and_future_key_closed(self):
        for now in (9,200,201):
            self.assertEqual(self.call(app=FixtureWebhook(self.config,self.readback,now=now)),404)
    def test_rotation_overlap_and_exact_retirement(self):
        new=self.makepin(self.other,150,300)
        cfg=replace(self.config,ring=KeyRing((self.pin,new)))
        for now,old_code,new_code in ((149,200,400),(150,200,200),(199,200,200),(200,400,200),(300,404,404)):
            app=FixtureWebhook(cfg,self.readback,now=now)
            self.assertEqual(self.call(app=app),old_code)
            self.assertEqual(self.call(self.token(key=self.second),app=app),new_code)
    def test_bad_rotation_refused(self):
        for new in (self.makepin(self.public,150,300),self.makepin(self.other,10,300),self.makepin(self.other,150,199)):
            cfg=replace(self.config,ring=KeyRing((self.pin,new)))
            self.assertEqual(self.call(app=FixtureWebhook(cfg,self.readback,now=175)),404)
        long=self.makepin(self.public,1,7*86400)
        overlap=self.makepin(self.other,2,7*86400+1)
        cfg=replace(self.config,ring=KeyRing((long,overlap)))
        self.assertEqual(self.call(app=FixtureWebhook(cfg,self.readback,now=175)),404)
    def test_thumbprint_canonical_and_metadata_not_authority(self):
        self.assertEqual(fingerprint(self.public),fingerprint({**self.public,"alg":"RS256"}))
        for bad in ({**self.public,"d":"AQAB"}, {**self.public,"alg":"HS256"},
                    {**self.public,"n":"AA"+self.public["n"]}, {**self.public,"e":"AQ"}):
            with self.assertRaises(TochkaError):
                fingerprint(bad)
    def test_undocumented_issuer_audience_not_fabricated(self):
        # The OpenAPI docs don't specify iss/aud; order binding and exact key
        # are mandatory. Never confuse the API bearer token with the webhook.
        self.assertEqual(self.call(),200)
        self.assertEqual(self.call(self.token({**self.payload,"iss":"untrusted-claim","aud":"not-policy"})),200)
    def test_authenticated_test_notification_unknown_schema_not_accepted(self):
        self.assertEqual(self.call(self.token({"webhookType":"acquiringInternetPayment"})),400)
        self.assertEqual(self.readback.calls,0)

if __name__=="__main__":
    unittest.main()
