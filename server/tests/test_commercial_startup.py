"""Offline commercial admission; all accounts, keys and mail are fictional."""
import os
import importlib
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import create_app, keys
import deploy_commercial_preflight as gate

ORIGIN = "https://court.example.invalid"
UID = 1001

def fixture_env(**updates):
    return dict({"COURTMON_VPS_DEPLOYMENT_STAGE":gate.STAGE,
        "COURTMON_LICENSE_MODE":"production","PUBLIC_BASE_URL":"https://courtmonitor.ru",
        "ADMINCENTER_DB":gate.DB_PATH,"LICENSE_PRIVATE_KEY":gate.KEY_PATH}, **updates)

def metadata(p):
    directory = p in ("/","/var","/var/lib","/etc",gate.STATE_DIR,gate.KEY_DIR)
    owner = UID if p in (gate.STATE_DIR,gate.DB_PATH,gate.KEY_PATH) else 0
    mode = (0o700 if p==gate.STATE_DIR else 0o750 if p==gate.KEY_DIR else 0o755) if directory else 0o600
    return SimpleNamespace(st_mode=(stat.S_IFDIR if directory else stat.S_IFREG)|mode,
        st_uid=owner,st_dev=1,st_nlink=1,st_size=1000)

class PreflightTests(unittest.TestCase):
    def admit(self,env,**changes):
        args=dict(platform="linux",uid=UID,service_user=gate.SERVICE_USER,probe=metadata)
        args.update(changes)
        return gate.assess(env,**args)
    def test_exact_stage_defaults_off_and_pilot_distinct(self):
        self.assertTrue(self.admit(fixture_env()))
        for change in ({"COURTMON_VPS_DEPLOYMENT_STAGE":"licensing-pilot"},
                       {"COURTMON_LICENSE_MODE":"development"},{"HOST":"0.0.0.0"},
                       {"ADMINCENTER_DB":"/invalid.db"},{"LICENSE_PRIVATE_KEY":"/invalid.pem"},
                       {"FLASK_DEBUG":"1"},{"GUNICORN_CMD_ARGS":"test"},
                       {"PUBLIC_BASE_URL":"https://example.invalid"}):
            with self.subTest(change=tuple(change)): self.assertFalse(self.admit(fixture_env(**change)))
        self.assertFalse(self.admit(fixture_env(),uid=0))
        self.assertFalse(self.admit(fixture_env(),service_user="courtlic"))
        self.assertFalse(self.admit(fixture_env(),platform="win32"))
    def test_provider_and_synthetic_configuration_denied_without_probing(self):
        for name in ("WEBHOOK_SECRET","TOCHKA_TOKEN","PAYMENT_VERSIONED_TARIFF_SYNTHETIC",
                     "YOOKASSA_SHOP_ID","ROBOKASSA_PASSWORD"):
            with self.subTest(name=name):
                self.assertFalse(self.admit(fixture_env(**{name:"fixture"}),probe=lambda _:self.fail("metadata probed")))
    def test_mail_explicit_and_tls_only(self):
        fields={"ACCOUNT_SMTP_HOST":"smtp.example.invalid","ACCOUNT_SMTP_USER":"fixture",
            "ACCOUNT_SMTP_PASSWORD":"fixture","ACCOUNT_SMTP_FROM":"operator@example.invalid"}
        self.assertFalse(self.admit(fixture_env(**fields)))
        self.assertFalse(self.admit(fixture_env(COMMERCIAL_ACCOUNT_MAIL_ENABLED="1")))
        self.assertTrue(self.admit(fixture_env(COMMERCIAL_ACCOUNT_MAIL_ENABLED="1",**fields)))
        self.assertFalse(self.admit(fixture_env(COMMERCIAL_ACCOUNT_MAIL_ENABLED="1",ACCOUNT_SMTP_PORT="25",**fields)))
        self.assertFalse(self.admit(fixture_env(COMMERCIAL_ACCOUNT_MAIL_ENABLED="1",ACCOUNT_SMTP_UNKNOWN="fixture",**fields)))
    def test_owner_private_config_strict_and_independent(self):
        key = os.urandom(32)
        fields = {"COMMERCIAL_ACCOUNT_MAIL_ENABLED":"1",
                  gate.OWNER_ENROLLMENT_FLAG:"1",gate.OWNER_ENROLLMENT_KEY:key.hex()}
        self.assertEqual(gate.owner_enrollment_key_from_env(fields),key)
        for change in ({gate.OWNER_ENROLLMENT_FLAG:"0"},{gate.OWNER_ENROLLMENT_FLAG:"invalid"},
                       {gate.OWNER_ENROLLMENT_KEY:""},{gate.OWNER_ENROLLMENT_KEY:"x"*64},
                       {gate.OWNER_ENROLLMENT_KEY:"0"*64},{"COMMERCIAL_ACCOUNT_MAIL_ENABLED":"0"},
                       {"COMMERCIAL_OWNER_ENROLLMENT_UNKNOWN":"1"}):
            self.assertIsNone(gate.owner_enrollment_key_from_env(dict(fields,**change)))
        # Invalid optional owner material never enables the feature or disables
        # the otherwise valid owner-independent login/reset service.
        mail = {"ACCOUNT_SMTP_HOST":"smtp.example.invalid","ACCOUNT_SMTP_USER":"fixture",
                "ACCOUNT_SMTP_PASSWORD":"fixture","ACCOUNT_SMTP_FROM":"operator@example.invalid"}
        self.assertTrue(self.admit(fixture_env(**dict(fields,**mail,**{gate.OWNER_ENROLLMENT_KEY:"invalid"}))))

    def test_staff_explicit_valid_mfa(self):
        key=Fernet.generate_key().decode()
        self.assertFalse(self.admit(fixture_env(STAFF_MFA_FERNET_KEY=key)))
        self.assertFalse(self.admit(fixture_env(STAFF_DASHBOARD_ENABLED="1")))
        self.assertFalse(self.admit(fixture_env(STAFF_DASHBOARD_ENABLED="1",STAFF_MFA_FERNET_KEY="fixture")))
        self.assertTrue(self.admit(fixture_env(STAFF_DASHBOARD_ENABLED="1",STAFF_MFA_FERNET_KEY=key)))
    def test_private_artifact_metadata(self):
        for path in (gate.STATE_DIR,gate.KEY_DIR,gate.ENV_PATH,gate.DB_PATH,gate.KEY_PATH):
            def bad(p):
                m=metadata(p)
                if p==path: m.st_mode=stat.S_IFLNK|0o777
                return m
            with self.subTest(path=path): self.assertFalse(self.admit(fixture_env(),probe=bad))
    def test_readonly_owner_admission_requires_existing_decryptable_owner(self):
        import sqlite3
        key=Fernet.generate_key();cipher=Fernet(key)
        env=fixture_env(STAFF_DASHBOARD_ENABLED="1",STAFF_MFA_FERNET_KEY=key.decode())
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)/"synthetic.sqlite"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE staff_users(role TEXT, enabled INTEGER, totp_secret TEXT)")
            with patch.dict(os.environ,env,clear=True),patch.object(gate,"DB_PATH",str(path)), \
                 patch.object(gate,"assess",return_value=True),patch("deploy_readiness._check_artifacts",return_value=True):
                self.assertFalse(gate.commercial_is_ready())
                with sqlite3.connect(path) as db:
                    db.execute("INSERT INTO staff_users VALUES('support',1,?)",(cipher.encrypt(b"x"*20).decode(),))
                    db.execute("INSERT INTO staff_users VALUES('owner',0,?)",(cipher.encrypt(b"x"*20).decode(),))
                self.assertFalse(gate.commercial_is_ready())
                with sqlite3.connect(path) as db:
                    db.execute("INSERT INTO staff_users VALUES('owner',1,?)",("fixture-invalid",))
                self.assertFalse(gate.commercial_is_ready())
                with sqlite3.connect(path) as db:
                    db.execute("INSERT INTO staff_users VALUES('owner',1,?)",(cipher.encrypt(b"x"*20).decode(),))
                self.assertTrue(gate.commercial_is_ready())
                with sqlite3.connect(path) as db: self.assertEqual(db.execute("SELECT count(*) FROM staff_users").fetchone()[0],4)
    def test_invalid_key_or_missing_owner_seed_denied(self):
        cipher=Fernet(Fernet.generate_key())
        self.assertTrue(gate._valid_owner_seed(cipher,cipher.encrypt(b"x"*20).decode()))
        self.assertFalse(gate._valid_owner_seed(cipher,"fixture"))
        self.assertFalse(gate._valid_owner_seed(cipher,cipher.encrypt(b"x").decode()))

class RouteTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        env=patch.dict(os.environ, {"COURTMON_LICENSE_MODE":"development"},clear=True)
        env.start();self.addCleanup(env.stop)
        private=patch.object(keys,"load_private",return_value=Ed25519PrivateKey.from_private_bytes(os.urandom(32)))
        private.start();self.addCleanup(private.stop)
        self.sent=[]
    def app(self,mail=False,staff=False,*,seed_account=None,owner_key=None,pending_key=None,
            mailer_available=True):
        if staff:
            os.environ["STAFF_DASHBOARD_ENABLED"]="1"
            os.environ["STAFF_MFA_FERNET_KEY"]=Fernet.generate_key().decode()
        db=Path(self.temp.name)/"synthetic.sqlite"
        first=create_app(db,public_base_url=ORIGIN)
        first.config["STORE"].close_current()
        os.environ["COURTMON_LICENSE_MODE"]="production"
        actual=create_app(db, public_base_url=ORIGIN,
                           account_mailer=(lambda *a:self.sent.append(a)) if mail else None)
        self.addCleanup(actual.config["STORE"].close_current)
        service=actual.config["ACCOUNTS"]
        if seed_account is not None:
            email,password=seed_account
            # Explicit fictional policy only to seed a pre-existing account.
            # The actual commercial stage below clears ordinary registration.
            from registration_policy_fixture import enable, ACCEPTANCE
            enable(service)
            _, token=service.challenge(email,"register","fixture",acceptance=ACCEPTANCE)
            service.complete_challenge(token,password,"register","fixture",acceptance=ACCEPTANCE)
        if pending_key is not None:
            from admincenter import owner_complimentary as Owner
            service.db.execute("BEGIN IMMEDIATE")
            Owner.install_schema(service.db)
            Owner.authorize_locked(service.db,
                email_fingerprint=Owner.fingerprint("owner-fixture@example.invalid",pending_key),
                authorization_ref="fixture-approval",now=service.now())
            service.db.commit()
        # Import only with synthetic reviewed admission and factory injection;
        # no production path opened; separate test proves default rejection.
        mailer=(lambda *a:self.sent.append(a)) if mail and mailer_available else None
        stage_env={"COMMERCIAL_ACCOUNT_MAIL_ENABLED":"1" if mail else "0",
                   "STAFF_DASHBOARD_ENABLED":"1" if staff else "0"}
        if owner_key is not None:
            stage_env.update({gate.OWNER_ENROLLMENT_FLAG:"1",gate.OWNER_ENROLLMENT_KEY:owner_key.hex()})
        with patch.object(gate,"commercial_is_ready",return_value=True), patch("admincenter.create_app",return_value=actual), \
             patch("admincenter.mailer.mailer_from_env",return_value=mailer):
            with patch.dict(os.environ,stage_env):
                # Reload to test actual WSGI import surface, not a copied gate.
                import sys
                sys.modules.pop("run_commercial",None)
                module=importlib.import_module("run_commercial")
        return module.app
    def test_unadmitted_entrypoint_never_constructs_factory(self):
        import sys
        sys.modules.pop("run_commercial",None)
        with patch.object(gate,"commercial_is_ready",return_value=False), patch("admincenter.create_app") as factory:
            with self.assertRaises(RuntimeError): importlib.import_module("run_commercial")
            factory.assert_not_called()
    def test_default_routes_and_no_payment_surface(self):
        app=self.app()
        client=app.test_client()
        self.assertEqual(client.get("/api/health").status_code,200)
        self.assertEqual(client.get("/account").status_code,200)
        with client.get("/static/account_cabinet.js") as asset: self.assertEqual(asset.status_code,200)
        for route in ("/api/account/register","/api/account/reset","/api/account/verify","/api/account/reset/complete",
                      "/api/staff/login","/api/account/checkout","/api/account/autorenew",
                      "/pay/synthetic/create","/pay/synthetic/autorenew/on","/api/webhook/payment",
                      "/api/webhook/yookassa","/api/account/desktop/payment-check"):
            with self.subTest(route=route): self.assertEqual(client.post(route,json={}).status_code,404)
        self.assertEqual(client.get("/staff").status_code,404)
        self.assertEqual(client.get("/static/staff.js").status_code,404)
        self.assertEqual(client.get("/api/account/me").status_code,401)
        self.assertFalse(self.sent)
    def test_mail_does_not_open_registration_but_keeps_reset_and_login(self):
        email="fictional@example.invalid";password="synthetic-password-123"
        # Create the pre-existing fictional account before stage restrictions.
        app=self.app(mail=True,seed_account=(email,password))
        client=app.test_client()
        def post(path,data): return client.post(path,json=data,base_url=ORIGIN,headers={"Origin":ORIGIN})
        st=app.config["STORE"]
        service=app.config["ACCOUNTS"]
        before=st.conn.total_changes
        self.assertIsNone(service.challenge("new@example.invalid","register","fixture"))
        self.assertEqual(st.conn.total_changes,before)
        self.assertEqual(st.conn.execute("SELECT count(*) FROM personal_accounts").fetchone()[0],1)
        self.assertEqual(post("/api/account/register",{"email":"new@example.invalid"}).status_code,404)
        self.assertEqual(post("/api/account/verify",{"token":"invalid","password":password}).status_code,404)
        self.assertEqual(client.get("/account/verify",base_url=ORIGIN).status_code,404)
        self.assertEqual(st.conn.execute("SELECT count(*) FROM personal_accounts").fetchone()[0],1)
        self.assertEqual(st.conn.execute("SELECT count(*) FROM account_challenges").fetchone()[0],0)
        self.assertFalse(self.sent)
        self.assertEqual(post("/api/account/browser/login",{"email":email,"password":password}).status_code,200)
        status=client.get("/api/account/me",base_url=ORIGIN).json
        self.assertEqual(status["subscription_kind"],"trial")
        self.assertIsNot(status.get("new_checkout_available"),True)
        row=st.conn.execute("SELECT created_at,trial_until FROM personal_accounts").fetchone()
        self.assertEqual(row[1]-row[0],7*86400)
        self.assertEqual(st.conn.execute("SELECT count(*) FROM payments").fetchone()[0],0)
        self.assertEqual(post("/api/account/checkout",{}).status_code,404)
        self.assertEqual(client.get("/account/reset",base_url=ORIGIN).status_code,200)
        self.assertEqual(post("/api/account/reset",{"email":email}).status_code,202)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.sent[0][1],"reset")
        self.assertEqual(post("/api/account/reset/complete",{"token":self.sent[0][2],"password":"synthetic-revised-password-123"}).status_code,200)
        self.assertEqual(post("/api/account/browser/login",{"email":email,"password":"synthetic-revised-password-123"}).status_code,200)
    def test_private_key_without_pending_owner_stays_closed(self):
        app=self.app(mail=True,owner_key=os.urandom(32))
        client=app.test_client()
        self.assertFalse(app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]())
        self.assertEqual(client.post("/api/account/register",json={"email":"owner-fixture@example.invalid"}).status_code,404)
        self.assertEqual(client.get("/account/reset",base_url=ORIGIN).status_code,200)
        self.assertFalse(self.sent)

    def test_pending_owner_without_key_stays_closed(self):
        app=self.app(mail=True,pending_key=os.urandom(32))
        client=app.test_client()
        self.assertFalse(app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]())
        self.assertEqual(client.post("/api/account/register",json={"email":"owner-fixture@example.invalid"}).status_code,404)
        self.assertEqual(client.get("/account/reset",base_url=ORIGIN).status_code,200)
        self.assertFalse(self.sent)

    def test_pending_owner_without_actual_mail_stays_closed(self):
        key=os.urandom(32)
        app=self.app(mail=True,owner_key=key,pending_key=key,mailer_available=False)
        client=app.test_client()
        self.assertFalse(app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]())
        self.assertEqual(client.post("/api/account/register",json={"email":"owner-fixture@example.invalid"}).status_code,404)
        self.assertEqual(client.get("/account/reset",base_url=ORIGIN).status_code,404)
        self.assertFalse(self.sent)

    def test_matching_pending_owner_then_consumed_registration_closes(self):
        key=os.urandom(32)
        app=self.app(mail=True,owner_key=key,pending_key=key)
        client=app.test_client()
        service=app.config["ACCOUNTS"]
        def post(path,data): return client.post(path,json=data,base_url=ORIGIN,headers={"Origin":ORIGIN})
        self.assertTrue(app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]())
        self.assertEqual(client.get("/account/verify",base_url=ORIGIN).status_code,200)
        before=service.db.total_changes
        denied=post("/api/account/register",{"email":"unrelated@example.invalid"})
        self.assertEqual(denied.status_code,202)
        self.assertEqual(service.db.total_changes,before)
        self.assertFalse(self.sent)
        email="owner-fixture@example.invalid"; password="fixture-only-password-123"
        accepted=post("/api/account/register",{"email":email.upper()})
        self.assertEqual(accepted.json,denied.json)
        self.assertEqual(len(self.sent),1)
        self.assertEqual(post("/api/account/verify",{"token":self.sent[0][2],"password":password}).status_code,200)
        self.assertFalse(app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]())
        self.assertEqual(post("/api/account/register",{"email":email}).status_code,404)
        self.assertEqual(client.get("/account/verify",base_url=ORIGIN).status_code,404)
        self.assertEqual(post("/api/account/browser/login",{"email":email,"password":password}).status_code,200)
        self.assertEqual(client.get("/api/account/me",base_url=ORIGIN).json["subscription_kind"],"complimentary")
        self.assertEqual(service.db.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
        self.assertEqual(post("/api/account/checkout",{}).status_code,404)
        self.assertEqual(client.get("/account/reset",base_url=ORIGIN).status_code,200)

    def test_revoked_pending_owner_closes_registration_without_restart(self):
        from admincenter import owner_complimentary as Owner
        key=os.urandom(32)
        app=self.app(mail=True,owner_key=key,pending_key=key)
        client=app.test_client()
        service=app.config["ACCOUNTS"]
        self.assertTrue(app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]())
        service.db.execute("BEGIN IMMEDIATE")
        Owner.revoke_locked(service.db,authorization_ref="fixture-revoke",now=service.now())
        service.db.commit()
        self.assertFalse(app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"]())
        self.assertEqual(client.post("/api/account/register",json={"email":"owner-fixture@example.invalid"}).status_code,404)
        self.assertEqual(client.get("/account/reset",base_url=ORIGIN).status_code,200)
        self.assertFalse(self.sent)

    def test_existing_owner_and_support_role_access_remains_distinct(self):
        import base64
        from admincenter.staff_mfa import totp_for
        app=self.app(staff=True);staff=app.config["STAFF"]
        password="synthetic-staff-password-123"
        for role, expected in (("owner",200),("support",403)):
            email=role+"@example.invalid"
            seed=staff.create_staff(email,password,role)
            raw=base64.b32decode(seed+"="*((-len(seed))%8))
            otp=totp_for(raw,staff.now()//30)
            client=app.test_client()
            r=client.post("/api/staff/login",json={"email":email,"password":password,"otp":otp},
                          base_url=ORIGIN,headers={"Origin":ORIGIN})
            self.assertEqual(r.status_code,200)
            self.assertEqual(client.get("/api/staff/accounts",base_url=ORIGIN).status_code,200)
            self.assertEqual(client.get("/api/staff/payments",base_url=ORIGIN).status_code,expected)
            self.assertEqual(client.get("/staff",base_url=ORIGIN).status_code,200)
    def test_enabled_staff_still_requires_authority(self):
        app=self.app(staff=True);client=app.test_client()
        self.assertEqual(client.get("/api/staff/me").status_code,401)
        self.assertEqual(client.get("/api/staff/accounts").status_code,401)
        self.assertEqual(client.get("/api/staff/payments").status_code,401)
        with client.get("/static/staff.js") as asset: self.assertEqual(asset.status_code,200)
        # Read-only stage does not admit mutations even for unauthenticated callers.
        self.assertEqual(client.post("/api/staff/accounts/1/license",json={}).status_code,404)
        self.assertEqual(client.post("/api/webhook/payment",json={}).status_code,404)
        self.assertEqual(client.post("/api/staff/bootstrap",json={}).status_code,404)

if __name__=="__main__": unittest.main()
