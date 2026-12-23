import unittest,time,tempfile
from pathlib import Path
from unittest.mock import patch
from courtmon.personal_lan_trust_policy import GrantPolicy
from courtmon.personal_lan_trust_seed import *
NOW=int(time.time())
def policy(**changes):
    d=dict(v=1,grant_id="1"*32,edition="personal",profile="2"*64,account=None,source="3"*64,
           all_cases=True,case_refs=[],public_links=True,public_details=True)
    d.update(changes);return GrantPolicy.parse(d)
class TrustTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.identity=Identity.generate()
        cls.ctx=Context("personal","2"*64)
    def make(self):
        return Snapshot(self.ctx,self.identity).add(Grant(policy(),"4"*64,"5"*64,NOW,NOW+3600))
    def test_native_dpapi_disk_roundtrip_no_plaintext_and_revoke(self):
        s=self.make(); data=seal(s,now=NOW)
        self.assertNotIn(b"PRIVATE KEY",data);self.assertNotIn(b"5"*64,data)
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"synthetic-dpapi";p.write_bytes(data)
            restored=unseal(p.read_bytes(),self.ctx,now=NOW)
            self.assertEqual(restored.identity.pin,s.identity.pin)
            self.assertEqual(restored.live("1"*32,NOW).secret,"5"*64)
            self.assertIsNone(restored.live("1"*32,NOW+3600))
            revoked=restored.revoke("1"*32)
            p.write_bytes(seal(revoked,now=NOW))
            self.assertIsNone(unseal(p.read_bytes(),self.ctx,now=NOW).live("1"*32,NOW))
            with self.assertRaises(TrustError):revoked.add(s.grants[0])
    def test_wrong_profile_plaintext_and_corruption(self):
        data=seal(self.make(),now=NOW)
        for context in (Context("personal","7"*64),Context("commercial","2"*64,"8"*64)):
            with self.assertRaises(TrustError):unseal(data,context,now=NOW)
        for bad in (b"plaintext",data[:40]+b"!",data[:15]):
            with self.assertRaises(TrustError):unseal(bad,self.ctx,now=NOW)
        with patch("courtmon.secretstore.available",return_value=False):
            with self.assertRaises(TrustError):seal(self.make(),now=NOW)
    def test_mismatch_and_duplicate_rejected(self):
        s=self.make()
        with self.assertRaises(TrustError):seal(Snapshot(self.ctx,Identity(s.identity.certificate,s.identity.key,"0"*64)),now=NOW)
        with self.assertRaises(TrustError):s.add(s.grants[0])
        with self.assertRaises(TrustError):s.add(Grant(policy(profile="9"*64,grant_id="a"*32),"6"*64,"7"*64,NOW,NOW+180))
    def test_positive_confirm_expiry_and_replay(self):
        now=[NOW];g=EnrollmentGate(lambda:now[0])
        with self.assertRaises(TrustError):g.begin(policy(),"4"*64,authenticated=False)
        code=g.begin(policy(),"4"*64,authenticated=True)
        with self.assertRaises(TrustError):g.confirm("4"*64,code,approved=False,expires=NOW+3600)
        with self.assertRaises(TrustError):g.confirm("4"*64,code,approved=True,expires=NOW+3600)
        code=g.begin(policy(),"4"*64,authenticated=True);now[0]+=180
        with self.assertRaises(TrustError):g.confirm("4"*64,code,approved=True,expires=NOW+3600)
        code=g.begin(policy(),"4"*64,authenticated=True)
        with self.assertRaises(TrustError):g.confirm("6"*64,code,approved=True,expires=NOW+3600)
        code=g.begin(policy(),"4"*64,authenticated=True)
        grant=g.confirm("4"*64,code,approved=True,expires=NOW+3600)
        self.assertEqual(len(grant.secret),64)
        with self.assertRaises(TrustError):g.confirm("4"*64,code,approved=True,expires=NOW+3600)
