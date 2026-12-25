"""Synthetic display/status contract, no routes, native client or real signing."""
import base64
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import unittest

from admincenter.accounts import Accounts, DesktopTransferRequired
from admincenter.keys import canonical
from admincenter.mobile_authority import MobileAuthority, Unavailable
from admincenter.mobile_status import AUDIENCE
from admincenter.storage import Storage
from durable_link_channel_lab import DurableLinkLab, _digest
from phone_status_display_contract import (
    DisplayAdmission, ForegroundNonceFence, PhoneStatusDisplay, StatusUnavailable,
    UNKNOWN, OFFLINE, issue_fixture_status,
)
from test_mobile_reader_authority_boundary import NOW, PHONE, PC_A, PC_B, register, pair, login
from test_mobile_status import KEY_ID, sign, verify


def fixture():
    return json.loads((Path(__file__).resolve().parents[2] /
        "tests/fixtures/phone_status_display_fixture.json").read_text(encoding="utf-8"))


def nonce(char):
    return base64.urlsafe_b64encode(char.encode("ascii")*16).decode().rstrip("=")


def opaque_context(raw, device=PHONE, *, issued=NOW-1, expires=NOW+100):
    return DisplayAdmission("a"*64,1,_digest("session",raw).hex(),
        _digest("device",device).hex(),"b"*64,issued,expires,True)


class PortableDisplayTests(unittest.TestCase):
    def setUp(self):
        self.raw="pm2_"+"Z"*43  # deterministic dummy only; not a credential
        self.clock=NOW
        self.context=opaque_context(self.raw)
        self.current=self.context
        self.fence=ForegroundNonceFence()
        self.fixture=fixture()
        self.envelope=self.fixture["envelope"]

    def controller(self, **kw):
        args=dict(expected=self.context,current=lambda:self.current,
            now=lambda:self.clock,key_id=KEY_ID,verifier=verify,nonce_fence=self.fence)
        args.update(kw)
        return PhoneStatusDisplay(**args)

    def wire(self, **changes):
        p={**self.envelope["payload"],**changes}
        return canonical({"payload":p,"sig":base64.b64encode(sign(canonical(p))).decode()})

    def test_existing_portable_fixture_exact_dummy_signature_and_display_only(self):
        f=self.fixture
        self.assertNotIn(self.raw,json.dumps(f))
        self.assertEqual(f["envelope"]["payload"]["audience"],AUDIENCE)
        self.assertEqual(f["canonical_payload_utf8"].encode(),canonical(f["envelope"]["payload"]))
        self.assertEqual(f["canonical_envelope_utf8"].encode(),canonical(f["envelope"]))
        d=self.controller()
        self.assertEqual(d.display(online=True),UNKNOWN)
        req=d.begin(nonce("a"),online=True)
        self.assertTrue(d.accept(req,f["canonical_envelope_utf8"].encode(),self.raw,PHONE,online=True))
        self.assertEqual(d.display(online=True).state,"confirmed")
        self.assertEqual(d.display(online=True).access_until,NOW+60)
        self.assertFalse(d.accept(req,f["canonical_envelope_utf8"].encode(),self.raw,PHONE,online=True))
        self.assertEqual(d.display(online=True).state,"confirmed")

    def test_offline_clears_display_and_pending_no_offline_permit(self):
        d=self.controller()
        req=d.begin(nonce("a"),online=True)
        self.assertTrue(d.accept(req,self.wire(),self.raw,PHONE,online=True))
        self.assertEqual(d.display(online=False),OFFLINE)
        self.assertEqual(d.display(online=True),UNKNOWN)
        req=d.begin(nonce("b"),online=True)
        self.assertEqual(d.display(online=False),OFFLINE)
        self.assertFalse(d.accept(req,self.wire(nonce=nonce("b")),self.raw,PHONE,online=True))
        self.assertEqual(d.display(online=True),UNKNOWN)

    def test_late_old_callback_does_not_spend_newer_pending(self):
        d=self.controller()
        old=d.begin(nonce("a"),online=True)
        new=d.begin(nonce("b"),online=True)
        self.assertFalse(d.accept(old,self.wire(),self.raw,PHONE,online=True))
        self.assertTrue(d.accept(new,self.wire(nonce=nonce("b")),self.raw,PHONE,online=True))
        self.assertFalse(d.accept(old,self.wire(),self.raw,PHONE,online=True))
        self.assertEqual(d.display(online=True).state,"confirmed")
        with self.assertRaises(StatusUnavailable):
            d.begin(nonce("b"),online=True)

    def test_duplicate_or_unknown_status_never_becomes_display(self):
        good=self.wire()
        p=self.envelope["payload"]
        duplicate=b'{"payload":'+canonical(p)+b',"payload":'+canonical(p)+b',"sig":'+json.dumps(self.envelope["sig"]).encode()+b'}'
        nested=good.replace(b'"v":1',b'"v":1,"v":1')
        for raw in (duplicate,nested,good+b" garbage",b"[]" ,b"x"*4097,
                    self.wire(notes="synthetic"),self.wire(items=[]),
                    self.wire(generation="b"*64),self.wire(checked_at=True),
                    self.wire(access_until=NOW+61)):
            d=self.controller(nonce_fence=ForegroundNonceFence())
            req=d.begin(nonce("a"),online=True)
            self.assertFalse(d.accept(req,raw,self.raw,PHONE,online=True))
            self.assertEqual(d.display(online=True),UNKNOWN)
            self.assertFalse(d.accept(req,good,self.raw,PHONE,online=True))

    def test_wrong_recipient_nonce_signature_or_verifier_rejected(self):
        for wire,raw,device in ((self.wire(nonce=nonce("b")),self.raw,PHONE),
            (self.wire(device_id="synthetic_other_phone"),self.raw,PHONE),
            (self.wire(), "pm2_"+"Y"*43,PHONE),
            (self.wire(),self.raw,"synthetic_other_phone"),
            (self.wire(key_id="other"),self.raw,PHONE),
            (canonical({**self.envelope,"sig":"A"*88}),self.raw,PHONE)):
            d=self.controller(nonce_fence=ForegroundNonceFence())
            req=d.begin(nonce("a"),online=True)
            self.assertFalse(d.accept(req,wire,raw,device,online=True))
            self.assertEqual(d.display(online=True),UNKNOWN)
        d=self.controller(verifier=lambda *_:False)
        req=d.begin(nonce("a"),online=True)
        self.assertFalse(d.accept(req,self.wire(),self.raw,PHONE,online=True))

    def test_generation_changes_during_verify_and_rekey_cannot_reuse_nonce(self):
        def changed(msg,sig):
            self.current=replace(self.context,generation="c"*64)
            return verify(msg,sig)
        d=self.controller(verifier=changed)
        req=d.begin(nonce("a"),online=True)
        self.assertFalse(d.accept(req,self.wire(),self.raw,PHONE,online=True))
        self.assertEqual(d.display(online=True),UNKNOWN)
        new=self.controller(expected=self.current)
        with self.assertRaises(StatusUnavailable):
            new.begin(nonce("a"),online=True)  # same shared controller nonce fence
        req=new.begin(nonce("b"),online=True)
        self.assertTrue(new.accept(req,self.wire(nonce=nonce("b")),self.raw,PHONE,online=True))

    def test_new_request_during_signature_verification_fences_old_result(self):
        newer=[]
        def reentrant(msg,sig):
            if not newer:
                newer.append(d.begin(nonce("b"),online=True))
            return verify(msg,sig)
        d=self.controller(verifier=reentrant)
        old=d.begin(nonce("a"),online=True)
        self.assertFalse(d.accept(old,self.wire(),self.raw,PHONE,online=True))
        self.assertEqual(d.display(online=True),UNKNOWN)
        self.assertTrue(d.accept(newer[0],self.wire(nonce=nonce("b")),self.raw,PHONE,online=True))

    def test_expiry_and_clock_rollback_never_extend_local_admission(self):
        self.context=replace(self.context,expires=NOW+10)
        self.current=self.context
        d=self.controller()
        req=d.begin(nonce("a"),online=True)
        self.assertTrue(d.accept(req,self.wire(),self.raw,PHONE,online=True))
        self.assertEqual(d.display(online=True).access_until,NOW+10)
        self.clock=NOW+9
        self.assertEqual(d.display(online=True).state,"confirmed")
        self.clock=NOW+10
        self.assertEqual(d.display(online=True),UNKNOWN)
        self.clock=NOW+1
        self.assertEqual(d.display(online=True),UNKNOWN)

    def test_not_phone_or_no_consent_cannot_begin_request(self):
        for ctx in (replace(self.context,role=0),replace(self.context,consent=False),
                    replace(self.context,expires=NOW),replace(self.context,generation="bad")):
            d=self.controller(expected=ctx,current=lambda:ctx,nonce_fence=ForegroundNonceFence())
            with self.assertRaises(StatusUnavailable):
                d.begin(nonce("a"),online=True)


class RealAuthoritySyntheticStatusTests(unittest.TestCase):
    def setUp(self):
        self.store=Storage(":memory:")
        self.addCleanup(self.store.conn.close)
        self.clock=[NOW]
        self.accounts=Accounts(self.store,clock=lambda:self.clock[0])
        self.mobile=MobileAuthority(self.accounts,enabled=True)
        self.web=register(self.accounts)
        self.raw,_=pair(self.mobile,self.web,PHONE)
        self.lab=DurableLinkLab(self.mobile,enabled=True)
        self.fence=ForegroundNonceFence()
        self.renew()

    def renew(self):
        _key,_challenge,self.exchange=self.lab.channel(self.raw,PHONE)
        row=self.accounts.db.execute("SELECT generation,session_digest,device_digest,issued,expires "
                                     "FROM lab_link_generation WHERE role=1").fetchone()
        self.context=DisplayAdmission("a"*64,1,row[1].hex(),row[2].hex(),row[0].hex(),
                                      row[3],row[4],True)

    def current(self):
        return self.context if self.exchange.current() else None

    def controller(self):
        return PhoneStatusDisplay(expected=self.context,current=self.current,
            now=lambda:self.clock[0],key_id=KEY_ID,verifier=verify,nonce_fence=self.fence)

    def issue(self,n):
        return issue_fixture_status(self.mobile,self.raw,PHONE,n,expected=self.context,
            current=self.current,now=lambda:self.clock[0],durable_check=self.exchange.check,
            key_id=KEY_ID,signer=sign)

    def test_actual_status_issuer_pc_transfer_does_not_revoke_independent_phone(self):
        d=self.controller()
        old_pc=login(self.accounts,kind="desktop",install=PC_A)
        req=d.begin(nonce("a"),online=True)
        before=self.accounts.db.total_changes
        self.assertTrue(d.accept(req,self.issue(nonce("a")),self.raw,PHONE,online=True))
        self.assertEqual(self.accounts.db.total_changes,before)
        with self.assertRaises(DesktopTransferRequired):
            login(self.accounts,kind="desktop",install=PC_B)
        new_pc=login(self.accounts,kind="desktop",install=PC_B,transfer=True)
        self.assertNotEqual(old_pc,new_pc)
        self.assertEqual(d.display(online=True).state,"confirmed")
        req=d.begin(nonce("b"),online=True)
        self.assertTrue(d.accept(req,self.issue(nonce("b")),self.raw,PHONE,online=True))
        # No PC lease signing and no status write/data capability asserted.

    def test_actual_generation_replacement_and_revocation_hide_late_status(self):
        old=self.controller()
        req=old.begin(nonce("a"),online=True)
        signed=self.issue(nonce("a"))
        self.renew()
        self.assertFalse(old.accept(req,signed,self.raw,PHONE,online=True))
        self.assertEqual(old.display(online=True),UNKNOWN)
        new=self.controller()
        with self.assertRaises(StatusUnavailable):
            new.begin(nonce("a"),online=True)
        req=new.begin(nonce("b"),online=True)
        self.assertTrue(new.accept(req,self.issue(nonce("b")),self.raw,PHONE,online=True))
        with self.assertRaises(Unavailable):
            self.mobile.revoke_phone(self.web,consent=False)
        self.assertEqual(new.display(online=True).state,"confirmed")
        self.mobile.revoke_phone(self.web,consent=True)
        self.assertEqual(new.display(online=True),UNKNOWN)
        with self.assertRaises(StatusUnavailable):
            self.issue(nonce("c"))

    def test_actual_paid_lapse_and_device_scope_fail_closed(self):
        d=self.controller()
        req=d.begin(nonce("a"),online=True)
        signed=self.issue(nonce("a"))
        self.assertTrue(d.accept(req,signed,self.raw,PHONE,online=True))
        self.accounts.db.execute("UPDATE firms SET paid_until='2001-01-01 00:00:00'")
        self.accounts.db.commit()
        self.assertEqual(d.display(online=True),UNKNOWN)
        with self.assertRaises(StatusUnavailable):
            self.issue(nonce("b"))
        with self.assertRaises(Unavailable):
            self.mobile.authorize(self.raw,"synthetic_other_phone")


if __name__ == "__main__":
    unittest.main()
