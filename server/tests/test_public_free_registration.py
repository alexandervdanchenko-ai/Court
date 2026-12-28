import importlib, os, sys, unittest
from pathlib import Path
from unittest.mock import patch
from test_ordinary_registration_stage import (OrdinaryInviteStageTests, RouteTests, ORIGIN, gate,
    create_app, stage, V2, POLICY, TERMS, NOTICE, ACCEPTANCE, BUYER, PASSWORD)
from admincenter import public_free_registration as Public
import ordinary_public_registration_stage as public_stage
class PublicFreeRegistrationTests(unittest.TestCase):
    setUp=RouteTests.setUp
    _post=OrdinaryInviteStageTests._post
    _seed_owner=OrdinaryInviteStageTests._seed_owner
    _env=OrdinaryInviteStageTests._env
    _reopen=OrdinaryInviteStageTests._reopen
    _owner_unchanged=OrdinaryInviteStageTests._owner_unchanged
    def _consume_pilot(self):
        app=self._reopen(self._env());c=app.test_client()
        self.assertEqual(self._post(c,"/api/account/register",{"email":BUYER,"acceptance":ACCEPTANCE}).status_code,202)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self._post(c,"/api/account/verify",{"token":self.sent[0][2],"password":PASSWORD,"acceptance":ACCEPTANCE}).status_code,200)
        self.sent.clear()
        return app.config["ACCOUNTS"].db.execute("SELECT consumed_account FROM ordinary_pilot_invite").fetchone()[0]
    def _public_env(self, **updates):
        prefix=public_stage.PREFIX
        env={prefix+k:v for k,v in {"ENABLED":"1","CONTRACT":V2.CONTRACT,
            "RELEASE_REF":"fixture-release-01","PILOT_ACCEPTANCE_REF":"fixture-pilot-proof-01",
            "PROXY_REVIEW_REF":"fixture-proxy-review-01","TERMS_VERSION":POLICY.terms_version,
            "TERMS_SHA256":POLICY.terms_sha256,"PRIVACY_NOTICE_VERSION":POLICY.privacy_notice_version,
            "PRIVACY_NOTICE_SHA256":POLICY.privacy_notice_sha256}.items()}
        env.update({"COMMERCIAL_ACCOUNT_MAIL_ENABLED":"1","STAFF_DASHBOARD_ENABLED":"0",
                    "COMMERCIAL_TRUST_LOCAL_CLIENT_IP":"1",gate.OWNER_ENROLLMENT_FLAG:"1",
                    gate.OWNER_ENROLLMENT_KEY:self.owner_key.hex()});env.update(updates);return env
    def _reopen_public(self, env, mail=True, docs=None):
        db=Path(self.temp.name)/"synthetic.sqlite"
        mailer=(lambda *a:self.sent.append(a)) if mail else None
        actual=create_app(db,public_base_url=ORIGIN,account_mailer=mailer)
        self.addCleanup(actual.config["STORE"].close_current)
        docs=docs if docs is not None else {stage.TERMS_PATH:TERMS,stage.PRIVACY_NOTICE_PATH:NOTICE}
        with patch.object(gate,"commercial_is_ready",return_value=True), patch("admincenter.create_app",return_value=actual), patch("admincenter.mailer.mailer_from_env",return_value=mailer),patch.object(stage,"_read_document",side_effect=lambda path:docs[path]),patch.object(public_stage,"_read_document",side_effect=lambda path:docs[path]),patch.dict(os.environ,env):
            sys.modules.pop("run_commercial",None)
            return importlib.import_module("run_commercial").app
    def _public_post(self,c,path,body):
        return c.post(path,json=body,base_url=ORIGIN,headers={"Origin":ORIGIN,"X-CourtMonitor-Client-IP":"192.0.2.31"},environ_overrides={"REMOTE_ADDR":"127.0.0.1"})
    def _closed(self,app):
        self.assertEqual(self._public_post(app.test_client(),"/api/account/register",{"policy_preview":True}).status_code,404)
        self._owner_unchanged(app)
    def test_requires_consumed_pilot_explicit_review_and_reviewed_proxy(self):
        self._seed_owner();self._closed(self._reopen_public(self._public_env()))
        self._consume_pilot();self._closed(self._reopen(self._env()))
        self._closed(self._reopen_public(self._public_env(COMMERCIAL_TRUST_LOCAL_CLIENT_IP="0")))
        self._closed(self._reopen_public(self._public_env(),mail=False))
        bad=self._public_env();bad.update(self._env());self._closed(self._reopen_public(bad))
        self._closed(self._reopen_public(self._public_env(**{public_stage.PREFIX+"TERMS_VERSION":"unreviewed-new-version"})))
        self._closed(self._reopen_public(self._public_env(),docs={stage.TERMS_PATH:TERMS}))
    def test_multiple_customers_one_trial_each_and_owner_unchanged(self):
        self._seed_owner();pilot=self._consume_pilot()
        app=self._reopen_public(self._public_env());c=app.test_client();p=lambda path,data:self._public_post(c,path,data)
        self.assertTrue(app.config["COURTMON_ORDINARY_PUBLIC_AVAILABLE"]())
        self.assertIsNone(app.config["COURTMON_ORDINARY_INVITE_AVAILABLE"])
        page=c.get("/account",base_url=ORIGIN).data
        self.assertIn(b'content="ordinary-contract-v2"',page)
        self.assertIn("Доступна бесплатная регистрация".encode(),page)
        for idx,email in enumerate(("first-public@example.invalid","second-public@example.invalid")):
            self.assertEqual(p("/api/account/register",{"email":email,"acceptance":ACCEPTANCE}).status_code,202)
            self.assertEqual(len(self.sent),idx+1)
            token=self.sent[-1][2]
            self.assertEqual(p("/api/account/verify",{"token":token,"password":PASSWORD,"acceptance":ACCEPTANCE}).status_code,200)
            self.assertEqual(p("/api/account/verify",{"token":token,"password":PASSWORD,"acceptance":ACCEPTANCE}).status_code,400)
            self.assertEqual(p("/api/account/register",{"email":email.upper(),"acceptance":ACCEPTANCE}).status_code,202)
            self.assertEqual(len(self.sent),idx+1)
            row=app.config["ACCOUNTS"].db.execute("SELECT id,created_at,trial_until FROM personal_accounts WHERE email=?",(email,)).fetchone()
            self.assertEqual(row[2]-row[1],7*86400)
        db=app.config["ACCOUNTS"].db
        self.assertEqual(db.execute("SELECT count(*) FROM personal_accounts").fetchone()[0],4)
        self.assertEqual(db.execute("SELECT count(*) FROM registration_public_account_v2").fetchone()[0],2)
        self.assertEqual(db.execute("SELECT consumed_account FROM ordinary_pilot_invite").fetchone()[0],pilot)
        self.assertEqual(db.execute("SELECT count(*) FROM registration_public_challenge_v2").fetchone()[0],0)
        for path in ("/api/account/checkout","/api/account/autorenew","/api/webhook/payment","/api/webhook/yookassa","/api/staff/login"):
            self.assertEqual(p(path,{}).status_code,404,path)
        self._owner_unchanged(app)
        self.assertTrue(self._reopen_public(self._public_env()).config["COURTMON_ORDINARY_PUBLIC_AVAILABLE"]())
        self._closed(self._reopen_public(self._public_env(**{public_stage.PREFIX+"RELEASE_REF":"changed-release-ref"})))
        self._closed(self._reopen(self._env()))
    def test_global_budgets_persist_across_restart_and_hour_rollover(self):
        self._seed_owner();self._consume_pilot()
        caps={**Public.LIMITS,"challenge-attempt":(900,2),"mail-hour":(3600,1),"mail-day":(86400,1)}
        with patch.object(Public,"LIMITS",caps):
            app=self._reopen_public(self._public_env());c=app.test_client()
            p=lambda email:self._public_post(c,"/api/account/register",{"email":email,"acceptance":ACCEPTANCE})
            self.assertEqual(p("bounded-first@example.invalid").status_code,202)
            self.assertEqual(p("bounded-second@example.invalid").status_code,202)
            self.assertEqual(len(self.sent),1)
            db=app.config["ACCOUNTS"].db
            before=db.execute("SELECT count(*) FROM account_throttle").fetchone()[0]
            self.assertEqual(p("bounded-third@example.invalid").status_code,202)
            self.assertEqual(app.config["ACCOUNTS"].db.execute("SELECT count(*) FROM account_throttle").fetchone()[0],before)
            again=self._reopen_public(self._public_env());c=again.test_client()
            self.assertEqual(p("bounded-after-restart@example.invalid").status_code,202)
            self.assertEqual(len(self.sent),1)
            service=again.config["ACCOUNTS"];now=service.now();service.clock=lambda:now+3700
            self.assertEqual(p("bounded-after-hour@example.invalid").status_code,202)
            self.assertEqual(len(self.sent),1)
            service.clock=lambda:now+86500
            self.assertEqual(p("bounded-next-day@example.invalid").status_code,202)
            self.assertEqual(len(self.sent),2)
            self.assertLessEqual(service.db.execute("SELECT count(*) FROM registration_public_budget_v2").fetchone()[0],4)
    def test_public_verify_budget_and_dynamic_owner_guard(self):
        self._seed_owner();self._consume_pilot()
        with patch.dict(Public.LIMITS,{"verify-attempt":(900,1)}):
            app=self._reopen_public(self._public_env());c=app.test_client();p=lambda path,data:self._public_post(c,path,data)
            self.assertEqual(p("/api/account/register",{"email":"verify-budget@example.invalid","acceptance":ACCEPTANCE}).status_code,202)
            token=self.sent[0][2]
            self.assertEqual(p("/api/account/verify",{"token":"invalid","password":PASSWORD,"acceptance":ACCEPTANCE}).status_code,400)
            body={"token":token,"password":PASSWORD,"acceptance":ACCEPTANCE}
            self.assertEqual(p("/api/account/verify",body).status_code,400)
            service=app.config["ACCOUNTS"];now=service.now();service.clock=lambda:now+901
            firm=service.db.execute("SELECT firm_id FROM owner_complimentary_grant WHERE singleton=1").fetchone()[0]
            app.config["STORE"].set_status(firm,"blocked")
            try:self.assertEqual(p("/api/account/verify",body).status_code,404)
            finally:app.config["STORE"].set_status(firm,"active")
            self.assertEqual(p("/api/account/verify",body).status_code,200)
            self._owner_unchanged(app)
    def test_public_limits_do_not_consume_password_reset_budget(self):
        self._seed_owner();self._consume_pilot()
        app=self._reopen_public(self._public_env());c=app.test_client()
        p=lambda path,data:self._public_post(c,path,data)
        for _ in range(25):
            self.assertEqual(p("/api/account/register",{"email":BUYER,"acceptance":ACCEPTANCE}).status_code,202)
        self.assertEqual(len(self.sent),0)
        for _ in range(35):
            self.assertEqual(p("/api/account/verify",{"token":"fictional-invalid","password":PASSWORD,"acceptance":ACCEPTANCE}).status_code,400)
        self.assertEqual(p("/api/account/reset",{"email":BUYER}).status_code,202)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(p("/api/account/reset/complete",{"token":self.sent[0][2],"password":PASSWORD}).status_code,200)
        self._owner_unchanged(app)
if __name__=="__main__":unittest.main()
