"""Actual Flask owner/support synthetic private worker acceptance, no network."""
from contextlib import closing
import base64
import hashlib
import os
from pathlib import Path
import re
import secrets
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from flask import template_rendered

from admincenter import create_app
from admincenter.staff_mfa import totp_for
from deploy_preflight import assess, DB_PATH, KEY_PATH
from private_staff_worker_lab import (ORIGIN, DB_NAME, KEY_NAME, MARKER,
    PrivateStaffLabError, build_private_staff_worker)


@unittest.skipUnless(os.name=="posix" and os.geteuid()>0,"unprivileged POSIX fixture")
class PrivateStaffWorkerTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="synthetic-private-staff-")
        self.addCleanup(temp.cleanup);self.root=Path(temp.name).resolve()
        self.db=self.root/DB_NAME;self.key=self.root/KEY_NAME
        key=Ed25519PrivateKey.generate()
        raw=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption())
        fd=os.open(self.key,os.O_EXCL|os.O_CREAT|os.O_WRONLY,0o600)
        with os.fdopen(fd,"wb") as target:target.write(raw)
        pin=hashlib.sha256(key.public_key().public_bytes(serialization.Encoding.DER,
                                    serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()
        fd=os.open(self.db,os.O_EXCL|os.O_CREAT|os.O_WRONLY,0o600);os.close(fd)
        self.now=1800000000;self.pw=secrets.token_urlsafe(24)
        self.owner="synthetic-owner@example.invalid";self.support="synthetic-support@example.invalid"
        env={"COURTMON_LICENSE_MODE":"development","LICENSE_PRIVATE_KEY":str(self.key),
             "PUBLIC_BASE_URL":ORIGIN,"STAFF_DASHBOARD_ENABLED":"1",
             "STAFF_MFA_FERNET_KEY":Fernet.generate_key().decode("ascii")}
        with patch.dict(os.environ,env,clear=True):
            app=create_app(self.db,public_base_url=ORIGIN,account_clock=lambda:self.now)
            accounts=app.config["ACCOUNTS"]
            _,token=accounts.challenge("synthetic-customer@example.invalid","register","synthetic")
            accounts.complete_challenge(token,self.pw,"register","synthetic")
            staff=app.config["STAFF"]; self.seeds={self.owner:staff.create_staff(self.owner,self.pw,"owner"),
                                                   self.support:staff.create_staff(self.support,self.pw,"support")}
            with accounts.db:
                accounts.db.execute("CREATE TABLE _courtmon_private_staff_marker(kind TEXT NOT NULL)")
                accounts.db.execute("INSERT INTO _courtmon_private_staff_marker VALUES (?)",(MARKER,))
            app.config["STORE"].close_current()
        env.update(COURTMON_LICENSE_MODE="production",COURTMON_PRIVATE_STAFF_LAB_MODE="synthetic-only",
                   ADMINCENTER_DB=str(self.db),COURTMON_LICENSE_PUBLIC_KEY_SHA256=pin)
        patcher=patch.dict(os.environ,env,clear=True);patcher.start();self.addCleanup(patcher.stop)

    def build(self):
        app=build_private_staff_worker(self.root,synthetic=True,clock=lambda:self.now)
        self.addCleanup(app.config["STORE"].close_current)
        return app

    def otp(self,email):
        seed=self.seeds[email]
        return totp_for(base64.b32decode(seed+"="*((-len(seed))%8)),self.now//30)

    def login(self,client,email,otp=None,origin=ORIGIN):
        return client.post("/api/staff/login",base_url=ORIGIN,headers={"Origin":origin},
                           json={"email":email,"password":self.pw,"otp":self.otp(email) if otp is None else otp})

    def csrf(self,client):
        page=client.get("/staff",base_url=ORIGIN)
        return re.search(r'name="court-staff-csrf" content="([a-f0-9]{64})"',page.text).group(1)

    def test_owner_support_actual_authenticated_summary_and_global_finance_scope(self):
        app=self.build()
        for email in (self.owner,self.support):
            c=app.test_client()
            self.assertEqual(c.get("/api/staff/me",base_url=ORIGIN).status_code,401)
            self.assertEqual(self.login(c,email,otp="wrong").status_code,401)
            r=self.login(c,email)
            self.assertEqual(r.status_code,200)
            self.assertIn("HttpOnly",r.headers["Set-Cookie"]);self.assertIn("Secure",r.headers["Set-Cookie"])
            contexts=[]
            def capture(sender,template,context,**kwargs):contexts.append(context)
            with template_rendered.connected_to(capture,app):
                page=c.get("/staff?month=2027-01",base_url=ORIGIN)
            self.assertEqual(page.status_code,200)
            summary=contexts[0]["summary"]
            if email==self.owner:
                self.assertEqual(summary["total_accounts"],1)
                self.assertEqual(summary["trial"],1)
                self.assertEqual(summary["confirmed_unrefunded_rub"],0)
                self.assertEqual(c.get("/api/staff/payments",base_url=ORIGIN).status_code,200)
            else:
                self.assertIsNone(summary)
                self.assertEqual(c.get("/api/staff/payments",base_url=ORIGIN).status_code,403)
                self.assertEqual(c.get("/api/staff/audit",base_url=ORIGIN).status_code,403)

    def test_https_loopback_exact_host_and_no_forwarded_headers(self):
        c=self.build().test_client()
        self.assertEqual(c.get("/staff",base_url=ORIGIN).status_code,200)
        for args in ({"base_url":"http://private-staff.example.invalid"},
                     {"base_url":"https://other.example.invalid"},
                     {"base_url":ORIGIN,"environ_overrides":{"REMOTE_ADDR":"192.0.2.1"}},
                     {"base_url":ORIGIN,"headers":{"X-Forwarded-For":"127.0.0.1"}},
                     {"base_url":ORIGIN,"headers":{"X-Forwarded-Proto":"https"}},
                     {"base_url":ORIGIN,"headers":{"Forwarded":"for=127.0.0.1"}},
                     {"base_url":ORIGIN,"headers":{"Authorization":"Bearer synthetic"}}):
            with self.subTest(args=args):self.assertEqual(c.get("/staff",**args).status_code,404)
        self.assertEqual(c.get("/staff",base_url=ORIGIN,environ_overrides={"REMOTE_ADDR":"::1"}).status_code,200)

    def test_exact_origin_and_csrf_logout(self):
        c=self.build().test_client()
        self.assertEqual(self.login(c,self.owner,origin="https://other.example.invalid").status_code,403)
        self.assertEqual(self.login(c,self.owner).status_code,200)
        csrf=self.csrf(c)
        path="/api/staff/logout"
        self.assertEqual(c.post(path,base_url=ORIGIN,headers={"Origin":ORIGIN},json={}).status_code,401)
        self.assertEqual(c.post(path,base_url=ORIGIN,headers={"Origin":"https://other.example.invalid","X-Court-Staff-CSRF":csrf},json={}).status_code,403)
        self.assertEqual(c.post(path,base_url=ORIGIN,headers={"Origin":ORIGIN,"X-Court-Staff-CSRF":csrf},json={}).status_code,200)
        self.assertEqual(c.get("/api/staff/me",base_url=ORIGIN).status_code,401)

    def test_readonly_boundary_blocks_other_routes_before_dispatch(self):
        app=self.build();c=app.test_client()
        self.assertEqual(self.login(c,self.owner).status_code,200)
        csrf=self.csrf(c);h={"Origin":ORIGIN,"X-Court-Staff-CSRF":csrf}
        account=c.get("/api/staff/accounts",base_url=ORIGIN).json["accounts"][0]
        aid=account["id"];before=account["paid_until"]
        self.assertEqual(c.get(f"/api/staff/accounts/{aid}",base_url=ORIGIN).status_code,200)
        for p in (f"/api/staff/accounts/{aid}/license","/api/staff/reports/import-email",
                  "/api/staff/reports/synthetic/status","/api/activate","/api/license",
                  "/api/account/register","/api/account/checkout","/api/webhook/payment",
                  "/api/webhook/yookassa","/pay/synthetic/create"):
            self.assertEqual(c.post(p,base_url=ORIGIN,headers=h,json={}).status_code,404,p)
        for p in ("/api/health","/api/pubkey","/account","/pay/synthetic","/static/account_cabinet.js",
                  "/static/account_challenge.js","/static/../staff.js","/api/staff/accounts/0"):
            self.assertEqual(c.get(p,base_url=ORIGIN).status_code,404,p)
        for p in ("/static/account.css","/static/staff.css","/static/staff.js"):
            self.assertEqual(c.get(p,base_url=ORIGIN).status_code,200,p)
        after=c.get(f"/api/staff/accounts/{aid}",base_url=ORIGIN).json
        self.assertEqual(after["paid_until"],before)
        self.assertEqual(after["orders"],[])

    def test_configuration_scope_and_missing_mfa_fail_before_factory(self):
        for env in ({"COURTMON_PRIVATE_STAFF_LAB_MODE":""},{"COURTMON_VPS_DEPLOYMENT_STAGE":"licensing-pilot"},
                    {"COURTMON_LICENSE_MODE":"development"},{"PUBLIC_BASE_URL":"https://actual.example.ru"},
                    {"STAFF_MFA_FERNET_KEY":""},{"YOOKASSA_SECRET_KEY":"synthetic-not-allowed"},
                    {"ACCOUNT_SMTP_HOST":"synthetic.invalid"},{"GUNICORN_CMD_ARGS":"--bind 0.0.0.0:8000"}):
            with self.subTest(env=tuple(env)),patch.dict(os.environ,env),patch("private_staff_worker_lab.create_app",side_effect=AssertionError("factory reached")):
                with self.assertRaises(PrivateStaffLabError):build_private_staff_worker(self.root,synthetic=True)
        with self.assertRaises(PrivateStaffLabError):build_private_staff_worker(self.root)

    def test_private_paths_marker_and_empty_payment_scope_fail_closed(self):
        for p,mode in ((self.root,0o755),(self.db,0o644),(self.key,0o644)):
            original=p.stat().st_mode&0o777
            try:
                p.chmod(mode)
                with self.assertRaises(PrivateStaffLabError):build_private_staff_worker(self.root,synthetic=True)
            finally:p.chmod(original)
        alias=self.root/"alias.sqlite";os.link(self.db,alias)
        try:
            with self.assertRaises(PrivateStaffLabError):build_private_staff_worker(self.root,synthetic=True)
        finally:alias.unlink()
        with patch.dict(os.environ,{"COURTMON_LICENSE_PUBLIC_KEY_SHA256":"0"*64}):
            with self.assertRaises(PrivateStaffLabError):build_private_staff_worker(self.root,synthetic=True)
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("UPDATE _courtmon_private_staff_marker SET kind='wrong'")
        with self.assertRaises(PrivateStaffLabError):build_private_staff_worker(self.root,synthetic=True)
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("UPDATE _courtmon_private_staff_marker SET kind=?",(MARKER,))
            firm=db.execute("SELECT id FROM firms").fetchone()[0]
            db.execute("INSERT INTO payments(firm_id,provider,ext_id) VALUES(?, 'synthetic', 'synthetic-other')",(firm,))
        with self.assertRaises(PrivateStaffLabError):build_private_staff_worker(self.root,synthetic=True)

    def test_existing_licensing_preflight_never_permits_staff(self):
        env={"COURTMON_VPS_DEPLOYMENT_STAGE":"licensing-pilot","COURTMON_LICENSE_MODE":"production",
             "ADMINCENTER_DB":DB_PATH,"LICENSE_PRIVATE_KEY":KEY_PATH,
             "PUBLIC_BASE_URL":"https://license.synthetic-courtmonitor.ru","STAFF_DASHBOARD_ENABLED":"1"}
        def no_probe(*args):raise AssertionError("no metadata probe after forbidden staff config")
        r=assess(env,platform="linux",uid=1000,service_user="courtlic",probe=no_probe)
        self.assertIn("STAFF_DASHBOARD_FORBIDDEN",r.errors)


if __name__=="__main__":
    unittest.main()
