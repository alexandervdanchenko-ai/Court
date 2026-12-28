import base64
import hashlib
import importlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from test_commercial_startup import RouteTests, ORIGIN, gate, create_app, keys
from registration_policy_fixture import (POLICY as LEGACY_POLICY, OFFER as LEGACY_OFFER,
                                         CONSENT as LEGACY_CONSENT, ACCEPTANCE as LEGACY_ACCEPTANCE)
from admincenter import registration_contract_v2 as V2
from admincenter.accounts import AuthError
import ordinary_registration_stage as stage

TERMS = b'fictional fixture free registration terms'
NOTICE = b'fictional fixture privacy information notice'
POLICY = V2.ContractPolicy(True, 'fixture-terms-v2', hashlib.sha256(TERMS).hexdigest(),
                           'fixture-privacy-v2', hashlib.sha256(NOTICE).hexdigest())

def acceptance(policy):
    return {'contract': V2.CONTRACT,
            'terms': {'accepted': True, 'version': policy.terms_version, 'sha256': policy.terms_sha256},
            'privacy_notice': {'acknowledged': True, 'version': policy.privacy_notice_version,
                               'sha256': policy.privacy_notice_sha256}}

ACCEPTANCE = acceptance(POLICY)

OWNER = "owner-fixture@example.invalid"
BUYER = "ordinary-fixture@example.invalid"
PASSWORD = "fixture-only-password-123"

class OrdinaryInviteStageTests(unittest.TestCase):
    setUp = RouteTests.setUp

    def _post(self, client, path, body):
        return client.post(path, json=body, base_url=ORIGIN, headers={"Origin": ORIGIN})

    def _seed_owner(self):
        self.owner_key = os.urandom(32)
        app = RouteTests.app(self, mail=True, owner_key=self.owner_key, pending_key=self.owner_key)
        c = app.test_client()
        p = lambda path, body: self._post(c, path, body)
        self.assertEqual(p("/api/account/register", {"email": OWNER}).status_code, 202)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(p("/api/account/verify", {"token": self.sent[0][2], "password": PASSWORD}).status_code, 200)
        self.sent.clear()
        db = app.config["ACCOUNTS"].db
        self.owner_before = tuple(db.execute("SELECT * FROM owner_complimentary_grant").fetchone())
        self.expires = app.config["ACCOUNTS"].now() + 600
        self.invite_key = os.urandom(32)
        p = self._post(c, "/api/account/desktop/login", {"email": OWNER, "password": PASSWORD,
                       "install_id": "owner-fixture-computer-1"})
        self.assertEqual(p.status_code, 200)
        self.assertEqual(p.json["state"], "active")
        self.owner_token = p.json["token"]
        self.owner_session_count = app.config["ACCOUNTS"].db.execute("SELECT count(*) FROM account_sessions").fetchone()[0]

    def _env(self, email=BUYER, policy=POLICY, **extra):
        prefix = stage.PREFIX
        env = {prefix + k: v for k,v in {
            "ENABLED":"1", "CONTRACT":V2.CONTRACT, "HMAC_KEY":self.invite_key.hex(),
            "EMAIL_DIGEST":stage.email_fingerprint(email,self.invite_key),
            "EXPIRES_AT":str(self.expires), "TERMS_VERSION":policy.terms_version,
            "TERMS_SHA256":policy.terms_sha256,"PRIVACY_NOTICE_VERSION":policy.privacy_notice_version,
            "PRIVACY_NOTICE_SHA256":policy.privacy_notice_sha256}.items()}
        env.update(extra)
        env.update({"COMMERCIAL_ACCOUNT_MAIL_ENABLED":"1", "STAFF_DASHBOARD_ENABLED":"0",
                    gate.OWNER_ENROLLMENT_FLAG:"1", gate.OWNER_ENROLLMENT_KEY:self.owner_key.hex()})
        return env

    def _reopen(self, env, mail=True, documents=None):
        db=Path(self.temp.name)/"synthetic.sqlite"
        mailer=(lambda *a:self.sent.append(a)) if mail else None
        actual=create_app(db,public_base_url=ORIGIN,account_mailer=mailer)
        self.addCleanup(actual.config["STORE"].close_current)
        documents = documents if documents is not None else {stage.TERMS_PATH:TERMS,stage.PRIVACY_NOTICE_PATH:NOTICE}
        with patch.object(gate,"commercial_is_ready",return_value=True), \
             patch("admincenter.create_app",return_value=actual), \
             patch("admincenter.mailer.mailer_from_env",return_value=mailer), \
             patch.object(stage,"_read_document",side_effect=lambda path: documents[path]), \
             patch.dict(os.environ,env):
            sys.modules.pop("run_commercial",None)
            return importlib.import_module("run_commercial").app

    def _owner_unchanged(self, app):
        db=app.config["ACCOUNTS"].db
        self.assertEqual(tuple(db.execute("SELECT * FROM owner_complimentary_grant").fetchone()),self.owner_before)
        self.assertEqual(db.execute("SELECT count(*) FROM payments").fetchone()[0],0)
        self.assertGreaterEqual(db.execute("SELECT count(*) FROM account_sessions").fetchone()[0],self.owner_session_count)
        c=app.test_client()
        response=c.post("/api/account/desktop/lease",json={"install_id":"owner-fixture-computer-1"},
                        base_url=ORIGIN,headers={"Authorization":"Bearer "+self.owner_token})
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.json["state"],"active")

    def test_exact_invite_trial_owner_and_restart(self):
        self._seed_owner()
        env=self._env()
        app=self._reopen(env)
        c=app.test_client()
        post=lambda path,data:self._post(c,path,data)
        self.assertFalse(app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]())
        self.assertTrue(app.config["COURTMON_ORDINARY_INVITE_AVAILABLE"]())
        self.assertIn(b'content="ordinary-contract-v2"',c.get("/account",base_url=ORIGIN).data)
        self.assertIn(b'content="read-only"',c.get("/account",base_url=ORIGIN).data)
        self.assertIn(b'content="enabled"',c.get("/account",base_url=ORIGIN).data)
        preview=post("/api/account/register",{"policy_preview":True})
        self.assertEqual(preview.status_code,200)
        self.assertEqual(set(preview.json["registration_policy"]),{"contract","terms","privacy_notice"})
        self.assertEqual(preview.json["registration_policy"]["contract"],V2.CONTRACT)
        self.assertEqual(preview.json["registration_policy"]["terms"]["text"],TERMS.decode())
        self.assertEqual(preview.json["registration_policy"]["privacy_notice"]["text"],NOTICE.decode())
        # Reacquire per-request DB; count persistent rows rather than connection-local total_changes.
        def counts():
            db=app.config["ACCOUNTS"].db
            return tuple(db.execute("SELECT count(*) FROM "+table).fetchone()[0] for table in ("personal_accounts","account_challenges","registration_contract_challenge_v2"))
        before=counts()
        for invalid in (None, LEGACY_ACCEPTANCE,
                {**ACCEPTANCE,"privacy_notice":{"accepted":True,"version":POLICY.privacy_notice_version,"sha256":POLICY.privacy_notice_sha256}},
                {**ACCEPTANCE,"terms":{**ACCEPTANCE["terms"],"accepted":1}},
                {**ACCEPTANCE,"terms":{**ACCEPTANCE["terms"],"sha256":"0"*64}},
                {**ACCEPTANCE,"consent":True}):
            body={"email":BUYER}
            if invalid is not None:
                body["acceptance"]=invalid
            self.assertEqual(post("/api/account/register",body).status_code,400)
        self.assertEqual(counts(),before)
        self.assertEqual(self.sent,[])
        self.assertEqual(post("/api/account/register",{"email":"other@example.invalid","acceptance":ACCEPTANCE}).status_code,202)
        self.assertEqual(self.sent,[])
        self.assertEqual(post("/api/account/register",{"email":BUYER,"acceptance":ACCEPTANCE}).status_code,202)
        self.assertEqual(len(self.sent),1)
        token=self.sent[0][2]
        self.assertEqual(post("/api/account/verify",{"token":token,"password":PASSWORD}).status_code,400)
        self.assertEqual(post("/api/account/verify",{"token":token,"password":PASSWORD,"acceptance":LEGACY_ACCEPTANCE}).status_code,400)
        self.assertEqual(post("/api/account/verify",{"token":token,"password":PASSWORD,"acceptance":ACCEPTANCE}).status_code,200)
        db=app.config["ACCOUNTS"].db
        self.assertEqual(db.execute("SELECT count(*) FROM personal_accounts").fetchone()[0],2)
        row=db.execute("SELECT id,created_at,trial_until FROM personal_accounts WHERE email=?",(BUYER,)).fetchone()
        self.assertEqual(row[2]-row[1],7*86400)
        self.assertEqual(db.execute("SELECT consumed_account FROM ordinary_pilot_invite").fetchone()[0],row[0])
        self.assertEqual(tuple(db.execute("SELECT terms_sha256,privacy_notice_sha256 FROM registration_contract_acceptance_v2 WHERE account_id=?",(row[0],)).fetchone()),(POLICY.terms_sha256,POLICY.privacy_notice_sha256))
        self.assertEqual(db.execute("SELECT count(*) FROM registration_contract_challenge_v2").fetchone()[0],0)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='registration_acceptance'").fetchone():
            self.assertIsNone(db.execute("SELECT 1 FROM registration_acceptance WHERE account_id=?",(row[0],)).fetchone())
        self.assertEqual(post("/api/account/verify",{"token":token,"password":PASSWORD,"acceptance":ACCEPTANCE}).status_code,404)
        self.assertEqual(post("/api/account/register",{"policy_preview":True}).status_code,404)
        self.assertEqual(c.get("/account/verify",base_url=ORIGIN).status_code,404)
        r=post("/api/account/desktop/login",{"email":BUYER,"password":PASSWORD,"install_id":"ordinary-fixture-computer-2"})
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json["state"],"active")
        signed=json.loads(r.json["license"])
        keys.load_private().public_key().verify(base64.b64decode(signed["sig"]),keys.canonical(signed["payload"]))
        for path in ("/api/account/checkout","/api/account/autorenew","/api/webhook/payment","/api/webhook/yookassa","/api/staff/login","/api/staff/accounts/1/license"):
            self.assertEqual(post(path,{}).status_code,404,path)
        self._owner_unchanged(app)
        again=self._reopen(env)
        self.assertEqual(self._post(again.test_client(),"/api/account/register",{"policy_preview":True}).status_code,404)
        self._owner_unchanged(again)

    def test_wrong_document_owner_digest_and_no_mail_remain_closed(self):
        self._seed_owner()
        for env,mail,docs in ((self._env(OWNER),True,None),(self._env(),False,None),
                              (self._env(),True,{stage.TERMS_PATH:b"wrong",stage.PRIVACY_NOTICE_PATH:NOTICE})):
            app=self._reopen(env,mail,docs)
            self.assertEqual(self._post(app.test_client(),"/api/account/register",{"policy_preview":True}).status_code,404)
            self.assertIsNone(app.config["ACCOUNTS"].db.execute("SELECT 1 FROM sqlite_master WHERE name='ordinary_pilot_invite'").fetchone())
            self._owner_unchanged(app)

    def test_owner_block_and_review_close_pending_invite_dynamically(self):
        self._seed_owner()
        app=self._reopen(self._env())
        c=app.test_client()
        post=lambda path,data:self._post(c,path,data)
        st=app.config["STORE"]
        firm=app.config["ACCOUNTS"].db.execute(
            "SELECT firm_id FROM owner_complimentary_grant WHERE singleton=1").fetchone()[0]
        self.assertEqual(post("/api/account/register", {"email":BUYER,"acceptance":ACCEPTANCE}).status_code,202)
        self.assertEqual(len(self.sent),1)
        token=self.sent[0][2]
        body={"token":token,"password":PASSWORD,"acceptance":ACCEPTANCE}
        st.set_status(firm,"blocked")
        try:
            self.assertEqual(post("/api/account/register", {"policy_preview":True}).status_code,404)
            self.assertEqual(post("/api/account/verify",body).status_code,404)
        finally:
            st.set_status(firm,"active")
        with patch.object(st,"payment_review_pending",return_value=True):
            self.assertEqual(post("/api/account/register", {"policy_preview":True}).status_code,404)
            self.assertEqual(post("/api/account/verify",body).status_code,404)
        db=app.config["ACCOUNTS"].db
        self.assertIsNone(db.execute("SELECT id FROM personal_accounts WHERE email=?",(BUYER,)).fetchone())
        self.assertIsNone(db.execute("SELECT consumed_account FROM ordinary_pilot_invite WHERE singleton=1").fetchone()[0])
        self.assertEqual(post("/api/account/register", {"policy_preview":True}).status_code,200)
        self.assertEqual(post("/api/account/verify",body).status_code,200)
        self._owner_unchanged(app)

    def test_expiry_and_replacement_do_not_disable_owner(self):
        self._seed_owner()
        env=self._env()
        app=self._reopen(env)
        self.assertTrue(app.config["COURTMON_ORDINARY_INVITE_AVAILABLE"]())
        other=self._reopen(self._env("replacement@example.invalid"))
        self.assertEqual(self._post(other.test_client(),"/api/account/register",{"policy_preview":True}).status_code,404)
        app.config["ACCOUNTS"].clock=lambda:self.expires+1
        self.assertEqual(self._post(app.test_client(),"/api/account/register",{"policy_preview":True}).status_code,404)
        self.assertEqual(app.test_client().get("/api/health").status_code,200)
        self._owner_unchanged(other)

    def test_old_environment_and_missing_notice_are_closed(self):
        self._seed_owner()
        env=self._env()
        prefix=stage.PREFIX
        old={k:v for k,v in env.items() if k not in {prefix+x for x in
             ("CONTRACT","TERMS_VERSION","TERMS_SHA256","PRIVACY_NOTICE_VERSION","PRIVACY_NOTICE_SHA256")}}
        old.update({prefix+"OFFER_VERSION":LEGACY_POLICY.offer_version,
                    prefix+"OFFER_SHA256":LEGACY_POLICY.offer_sha256,
                    prefix+"CONSENT_VERSION":LEGACY_POLICY.consent_version,
                    prefix+"CONSENT_SHA256":LEGACY_POLICY.consent_sha256})
        for config,docs in ((old,None),(env,{stage.TERMS_PATH:TERMS})):
            app=self._reopen(config,documents=docs)
            self.assertEqual(self._post(app.test_client(),"/api/account/register",{"policy_preview":True}).status_code,404)
            self.assertIsNone(app.config["ACCOUNTS"].db.execute("SELECT 1 FROM sqlite_master WHERE name='ordinary_pilot_invite'").fetchone())
            self._owner_unchanged(app)

    def test_old_and_changed_contract_challenges_cannot_create_trial(self):
        self._seed_owner()
        env=self._env()
        raw_app=create_app(Path(self.temp.name)/"synthetic.sqlite",public_base_url=ORIGIN)
        self.addCleanup(raw_app.config["STORE"].close_current)
        legacy=raw_app.config["ACCOUNTS"]
        legacy.configure_invited_ordinary_registration(LEGACY_POLICY, offer_bytes=LEGACY_OFFER,
            consent_bytes=LEGACY_CONSENT, fingerprint=lambda email: stage.email_fingerprint(email,self.invite_key),
            expected_digest=stage.email_fingerprint(BUYER,self.invite_key), expires_at=self.expires)
        _,legacy_token=legacy.challenge(BUYER,"register","legacy-fixture",acceptance=LEGACY_ACCEPTANCE)
        app=self._reopen(env)
        client=app.test_client()
        self.assertEqual(self._post(client,"/api/account/verify",{"token":legacy_token,"password":PASSWORD,
                         "acceptance":ACCEPTANCE}).status_code,400)
        db=app.config["ACCOUNTS"].db
        self.assertEqual(db.execute("SELECT count(*) FROM personal_accounts").fetchone()[0],1)
        self.assertIsNone(db.execute("SELECT consumed_account FROM ordinary_pilot_invite").fetchone()[0])
        self.assertEqual(self._post(client,"/api/account/register",{"email":BUYER,"acceptance":ACCEPTANCE}).status_code,202)
        first_v2_token=self.sent[-1][2]
        db=app.config["ACCOUNTS"].db
        self.assertEqual(db.execute("SELECT count(*) FROM registration_contract_challenge_v2").fetchone()[0],1)
        with self.assertRaises(AuthError):
            legacy.complete_challenge(first_v2_token,PASSWORD,"register","legacy-fixture",acceptance=LEGACY_ACCEPTANCE)
        changed=V2.ContractPolicy(True,"fixture-terms-v3",POLICY.terms_sha256,
                                   POLICY.privacy_notice_version,POLICY.privacy_notice_sha256)
        current=self._reopen(self._env(policy=changed))
        c=current.test_client()
        accept=acceptance(changed)
        self.assertEqual(self._post(c,"/api/account/verify",{"token":first_v2_token,"password":PASSWORD,
                         "acceptance":accept}).status_code,400)
        db=current.config["ACCOUNTS"].db
        self.assertEqual(db.execute("SELECT count(*) FROM personal_accounts").fetchone()[0],1)
        self.assertEqual(db.execute("SELECT count(*) FROM firms").fetchone()[0],1)
        self.assertEqual(db.execute("SELECT count(*) FROM registration_acceptance").fetchone()[0],0)
        self.assertIsNone(db.execute("SELECT consumed_account FROM ordinary_pilot_invite").fetchone()[0])
        self.assertEqual(self._post(c,"/api/account/register",{"email":BUYER,"acceptance":accept}).status_code,202)
        self.assertEqual(self._post(c,"/api/account/verify",{"token":self.sent[-1][2],"password":PASSWORD,
                         "acceptance":accept}).status_code,200)
        db=current.config["ACCOUNTS"].db
        self.assertEqual(db.execute("SELECT count(*) FROM personal_accounts").fetchone()[0],2)
        self.assertEqual(db.execute("SELECT count(*) FROM registration_acceptance").fetchone()[0],0)
        self.assertEqual(db.execute("SELECT terms_version FROM registration_contract_acceptance_v2").fetchone()[0],changed.terms_version)
        self.assertEqual(db.execute("SELECT count(*) FROM registration_contract_challenge_v2").fetchone()[0],0)
        self._owner_unchanged(current)

if __name__ == "__main__":
    unittest.main()
