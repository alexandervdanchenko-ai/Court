"""Offline first-owner handoff: synthetic SQLite, fixture keys, Flask client only.

The production operator console itself is intentionally not invoked. Environment
metadata and private-file identity are fixture substitutes; the admission check,
bootstrap insertion, normal WSGI factory and staff session routes are real code.
"""
import base64
import importlib
import os
import re
import sqlite3
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import create_app, keys
from admincenter.staff import COOKIE
from admincenter.staff_mfa import totp_for
import deploy_commercial_preflight as gate
import deploy_staff_owner_bootstrap as B

ORIGIN = "https://court.example.invalid"
EMAIL = "first-staff@example.invalid"
PASSWORD = "distinct synthetic staff password"
NOW = 1800000000
UID = 1001

def fixture_metadata(p):
    directory = p in ("/", "/var", "/var/lib", "/etc", gate.STATE_DIR, gate.KEY_DIR)
    owner = UID if p in (gate.STATE_DIR, gate.DB_PATH, gate.KEY_PATH) else 0
    mode = (0o700 if p == gate.STATE_DIR else 0o750 if p == gate.KEY_DIR else 0o755) if directory else 0o600
    return SimpleNamespace(st_mode=(stat.S_IFDIR if directory else stat.S_IFREG) | mode,
        st_uid=owner, st_dev=1, st_nlink=1, st_size=1000)

class FirstOwnerChain(unittest.TestCase):
    def test_bootstrap_then_reopen_authorized_read_only_stage(self):
        clock=[NOW]
        key=Fernet.generate_key()
        cipher=Fernet(key)
        with tempfile.TemporaryDirectory(prefix="cm-first-owner-fixture-") as root:
            path=Path(root)/"synthetic.sqlite"
            with patch.dict(os.environ, {"COURTMON_LICENSE_MODE":"development"},clear=True), \
                 patch.object(keys,"load_private",return_value=Ed25519PrivateKey.generate()):
                disabled=create_app(path,public_base_url=ORIGIN,account_clock=lambda:clock[0])
                st=disabled.config["STORE"]
                self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM staff_users").fetchone()[0],0)
                # Existing synthetic record only, no registration workflow or payment.
                firm=st.create_firm("fixture",days=0)
                account=st.conn.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) VALUES(?,?,?,?,?)",
                    ("ordinary-fixture@example.invalid","fixture-not-a-credential",firm,NOW-5,NOW-5+7*86400)).lastrowid
                st.conn.commit()
                st.close_current()
                self.assertEqual(disabled.test_client().get("/staff",base_url=ORIGIN).status_code,404)
                env={"COURTMON_VPS_DEPLOYMENT_STAGE":gate.STAGE,"COURTMON_LICENSE_MODE":"production",
                    "PUBLIC_BASE_URL":"https://courtmonitor.ru","ADMINCENTER_DB":gate.DB_PATH,
                    "LICENSE_PRIVATE_KEY":gate.KEY_PATH,"STAFF_DASHBOARD_ENABLED":"1",
                    "STAFF_MFA_FERNET_KEY":key.decode("ascii")}
                self.assertTrue(gate.assess(env,platform="linux",uid=UID,service_user=gate.SERVICE_USER,probe=fixture_metadata))
                self.assertFalse(gate.assess({**env,"STAFF_MFA_FERNET_KEY":""},
                    platform="linux",uid=UID,service_user=gate.SERVICE_USER,probe=fixture_metadata))
                with patch.dict(os.environ,env,clear=True):
                    # Only fixture metadata/artifacts/path are substituted. The real
                    # startup admission still reads the owner seed from the existing
                    # SQLite file and enforces enabled owner role and decryption.
                    with patch.object(gate,"DB_PATH",str(path)), \
                         patch.object(gate,"assess",return_value=True), \
                         patch("deploy_readiness._check_artifacts",return_value=True):
                        self.assertFalse(gate.commercial_is_ready())
                        with sqlite3.connect(path,isolation_level=None) as conn:
                            B._empty_staff(conn)
                            email,hashed,seed,encrypted=B._prepare(EMAIL,PASSWORD,PASSWORD,cipher)
                            secret=base64.b32decode(seed)
                            enrollment=totp_for(secret,NOW//30)
                            B._commit_owner(conn,email,hashed,encrypted,cipher,enrollment,NOW)
                            self.assertEqual(conn.execute("SELECT role,enabled,last_totp_step FROM staff_users").fetchone(),("owner",1,NOW//30))
                            self.assertEqual(conn.execute("SELECT COUNT(*) FROM staff_sessions").fetchone()[0],0)
                            self.assertEqual(conn.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0],1)
                            self.assertEqual(conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
                        with patch.dict(os.environ,{"STAFF_MFA_FERNET_KEY":Fernet.generate_key().decode("ascii")}):
                            self.assertFalse(gate.commercial_is_ready())
                        self.assertTrue(gate.commercial_is_ready())
                        def fixture_factory(db_path,**kwargs):
                            self.assertEqual(Path(db_path),path)
                            return create_app(path,public_base_url=ORIGIN,account_clock=lambda:clock[0],**kwargs)
                        sys.modules.pop("run_commercial",None)
                        try:
                            with patch("admincenter.create_app",side_effect=fixture_factory):
                                app=importlib.import_module("run_commercial").app
                            self.assertEqual(app.config["COURTMON_STAFF_STAGE"],"read-only")
                            st=app.config["STORE"]
                            c=app.test_client()
                            def login(code):
                                return c.post("/api/staff/login",base_url=ORIGIN,headers={"Origin":ORIGIN},
                                    json={"email":EMAIL,"password":PASSWORD,"otp":code})
                            self.assertEqual(c.get("/api/staff/accounts",base_url=ORIGIN).status_code,401)
                            self.assertEqual(login(enrollment).status_code,401)
                            self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM staff_sessions").fetchone()[0],0)
                            clock[0]+=30
                            fresh=totp_for(secret,clock[0]//30)
                            result=login(fresh)
                            self.assertEqual(result.status_code,200)
                            self.assertTrue(all(x in result.headers["Set-Cookie"] for x in (COOKIE,"HttpOnly","Secure","SameSite=Lax","Path=/")))
                            self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM staff_sessions WHERE revoked_at IS NULL").fetchone()[0],1)
                            self.assertEqual(st.conn.execute("SELECT last_totp_step FROM staff_users").fetchone()[0],clock[0]//30)
                            self.assertEqual(c.get("/api/staff/me",base_url=ORIGIN).json["role"],"owner")
                            for route in ("/api/staff/accounts","/api/staff/accounts/"+str(account),"/api/staff/payments","/api/staff/audit"):
                                response=c.get(route,base_url=ORIGIN)
                                self.assertEqual(response.status_code,200)
                                self.assertNotIn("password_hash",response.text)
                                self.assertNotIn("totp_secret",response.text)
                                self.assertNotIn("token_hash",response.text)
                            self.assertEqual(c.get("/api/staff/accounts",base_url=ORIGIN).json["accounts"][0]["id"],account)
                            page=c.get("/staff",base_url=ORIGIN).text
                            self.assertNotIn('id="owner-tools"',page)
                            csrf=re.search(r'name="court-staff-csrf" content="([a-f0-9]{64})"',page).group(1)
                            headers={"Origin":ORIGIN,"X-Court-Staff-CSRF":csrf}
                            self.assertEqual(c.post("/api/staff/accounts/"+str(account)+"/license",base_url=ORIGIN,headers=headers,json={}).status_code,404)
                            self.assertEqual(c.post("/api/staff/logout",base_url=ORIGIN,headers=headers,json={}).status_code,200)
                            self.assertEqual(c.get("/api/staff/accounts",base_url=ORIGIN).status_code,401)
                            self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM staff_sessions WHERE revoked_at IS NULL").fetchone()[0],0)
                            self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM personal_accounts").fetchone()[0],1)
                            self.assertEqual(st.conn.execute("SELECT COUNT(*) FROM payments").fetchone()[0],0)
                            st.close_current()
                        finally:
                            sys.modules.pop("run_commercial",None)
