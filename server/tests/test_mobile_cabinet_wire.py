import base64,json,unittest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import mobile_cabinet_wire as C

class CabinetWireTests(unittest.TestCase):
    def setUp(self):
        self.key=Ed25519PrivateKey.generate()
        self.now=1800000000
        self.request=C.CabinetRequest("fixture","fixture_device_01","a"*64,
            base64.urlsafe_b64encode(b"a"*16).decode().rstrip("="),"fixture@example.invalid")
        self.body=dict(v=1,audience=C.AUDIENCE,key_id=self.request.key_id,
            device_id=self.request.device_id,grant_tag=self.request.grant_tag,nonce=self.request.nonce,
            email=self.request.email,kind="trial",checked_at=self.now,access_until=self.now+900,display_until=self.now+60)
    def wire(self, **kw):
        body=dict(self.body,**kw)
        sig=self.key.sign(C.DOMAIN+C._canonical(body))
        return C._canonical(dict(payload=body,sig=base64.b64encode(sig).decode()))
    def verify(self, wire, **kw):
        args=dict(now=self.now,pinned_key=self.key.public_key());args.update(kw)
        return C.verify_cabinet_wire(wire,self.request,**args)
    def test_trial_paid_owner(self):
        for kind in ("trial","paid","complimentary"):
            self.assertEqual(self.verify(self.wire(kind=kind)).kind,kind)
    def test_no_guessing_from_old_status(self):
        for key,value in (("audience","courtmonitor-commercial-mobile"),("kind","active"),("v",True)):
            with self.assertRaises(C.CabinetUnavailable):self.verify(self.wire(**{key:value}))
    def test_wrong_recipient(self):
        for key,value in (("email","other@example.invalid"),("device_id","other_device_00001"),("nonce","a"*22),
            ("grant_tag","b"*64),("key_id","other")):
            with self.assertRaises(C.CabinetUnavailable):self.verify(self.wire(**{key:value}))
    def test_deadlines(self):
        for update in (dict(display_until=self.now+61),dict(access_until=self.now),dict(checked_at=self.now+1),
                dict(kind="complimentary",access_until=self.now+901),dict(access_until=self.now+31*86400),
                dict(checked_at=True)):
            with self.assertRaises(C.CabinetUnavailable):self.verify(self.wire(**update))
        with self.assertRaises(C.CabinetUnavailable):self.verify(self.wire(),now=self.now+60)
    def test_wrong_signer_and_duplicate_fields(self):
        with self.assertRaises(C.CabinetUnavailable):self.verify(self.wire(),pinned_key=Ed25519PrivateKey.generate().public_key())
        duplicate=self.wire().replace(b'"v":1',b'"v":1,"v":1')
        with self.assertRaises(C.CabinetUnavailable):self.verify(duplicate)
    def test_strict_envelope(self):
        for wire in (b"x"*4097,b'{"payload":{},"sig":NaN}',self.wire(extra="x"),self.wire().replace(b'"sig":"',b'"sig":"!')):
            with self.assertRaises(C.CabinetUnavailable):self.verify(wire)
