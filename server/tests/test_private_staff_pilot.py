"""Actual private staff WSGI import, Flask routes and in-memory TLS acceptance."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import importlib
import os
from pathlib import Path
import re
import secrets
import sqlite3
import ssl
import stat
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.ec import generate_private_key, SECP256R1
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from flask import template_rendered

from admincenter import create_app
from admincenter.staff_mfa import totp_for
import private_staff_pilot as pilot
from deploy_preflight import assess, DB_PATH, KEY_PATH


def private_write(path, data):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as target:
        target.write(data)


def pem_private(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def tls_fixture(cert_path, key_path, host=pilot.HOST):
    key = generate_private_key(SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, host)])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now-timedelta(minutes=1)).not_valid_after(now+timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(host)]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False,path_length=None),critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),critical=False)
            .sign(key,hashes.SHA256()))
    private_write(cert_path,cert.public_bytes(serialization.Encoding.PEM))
    private_write(key_path,pem_private(key))
    return cert.fingerprint(hashes.SHA256()).hex()


def handshake(server_context, cert_path, hostname):
    # Actual OpenSSL handshake, encrypted memory BIO only, no listener/socket.
    client_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client_context.minimum_version = ssl.TLSVersion.TLSv1_2
    client_context.load_verify_locations(cafile=str(cert_path))
    cin, cout, sin, sout = [ssl.MemoryBIO() for _ in range(4)]
    client = client_context.wrap_bio(cin,cout,server_hostname=hostname)
    server = server_context.wrap_bio(sin,sout,server_side=True)
    done = [False,False]
    for _ in range(20):
        for i, peer in enumerate((client,server)):
            if not done[i]:
                try:
                    peer.do_handshake()
                    done[i] = True
                except ssl.SSLWantReadError:
                    pass
        for source,target in ((cout,sin),(sout,cin)):
            if source.pending:
                target.write(source.read())
        if all(done):
            return client, server
    raise AssertionError("TLS handshake did not finish")


@unittest.skipUnless(sys.platform=="linux" and os.geteuid()>0,"unprivileged Linux only")
class PrivateStaffPilotTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="synthetic-staff-deployment-")
        self.addCleanup(temp.cleanup);self.root=Path(temp.name).resolve()
        self.db=self.root/"synthetic-staff.sqlite"; self.signer=self.root/"synthetic-signing.pem"
        self.cert=self.root/"tls-cert.pem";self.tls_key=self.root/"tls-private.pem"
        signer=Ed25519PrivateKey.generate()
        private_write(self.signer,pem_private(signer));private_write(self.db,b"")
        pin=hashlib.sha256(signer.public_key().public_bytes(serialization.Encoding.DER,
                                    serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()
        tls_pin=tls_fixture(self.cert,self.tls_key)
        self.now=1800000000;self.pw=secrets.token_urlsafe(24)
        self.owner,self.support=pilot._IDENTITIES[:2]
        env={"COURTMON_LICENSE_MODE":"development","LICENSE_PRIVATE_KEY":str(self.signer),
             "PUBLIC_BASE_URL":pilot.ORIGIN,"STAFF_DASHBOARD_ENABLED":"1",
             "STAFF_MFA_FERNET_KEY":Fernet.generate_key().decode("ascii")}
        with patch.dict(os.environ,env,clear=True):
            app=create_app(self.db,public_base_url=pilot.ORIGIN,account_clock=lambda:self.now)
            accounts=app.config["ACCOUNTS"]
            _,token=accounts.challenge(pilot._IDENTITIES[2],"register","synthetic")
            accounts.complete_challenge(token,self.pw,"register","synthetic")
            staff=app.config["STAFF"]; self.seeds={self.owner:staff.create_staff(self.owner,self.pw,"owner"),
                                                   self.support:staff.create_staff(self.support,self.pw,"support")}
            with accounts.db:
                accounts.db.execute("CREATE TABLE _courtmon_private_staff_marker(kind TEXT NOT NULL)")
                accounts.db.execute("INSERT INTO _courtmon_private_staff_marker VALUES (?)",(pilot.MARKER,))
            app.config["STORE"].close_current()
        env.update(COURTMON_LICENSE_MODE="production",COURTMON_PRIVATE_STAFF_STAGE=pilot.STAGE,
                   ADMINCENTER_DB=str(self.db),COURTMON_LICENSE_PUBLIC_KEY_SHA256=pin,
                   COURTMON_STAFF_TLS_CERT_SHA256=tls_pin)
        patcher=patch.dict(os.environ,env,clear=True);patcher.start();self.addCleanup(patcher.stop)

    def build(self):
        app=pilot._build_admitted(self.db,self.signer,self.cert,self.tls_key,clock=lambda:self.now)
        self.addCleanup(app.config["STORE"].close_current)
        return app

    def otp(self,email):
        seed=self.seeds[email]
        return totp_for(base64.b32decode(seed+"="*((-len(seed))%8)),self.now//30)

    def login(self,client,email,otp=None,origin=pilot.ORIGIN):
        return client.post("/api/staff/login",base_url=pilot.ORIGIN,headers={"Origin":origin},
                           json={"email":email,"password":self.pw,"otp":self.otp(email) if otp is None else otp})

    def csrf(self,client):
        return re.search(r'name="court-staff-csrf" content="([a-f0-9]{64})"',
                         client.get("/staff",base_url=pilot.ORIGIN).text).group(1)

    def test_exact_native_tls_hostname_certificate_and_ciphertext(self):
        context=pilot._tls_context(self.cert,self.tls_key,os.environ["COURTMON_STAFF_TLS_CERT_SHA256"])
        c,s=handshake(context,self.cert,pilot.HOST)
        self.assertIn(c.version(),("TLSv1.2","TLSv1.3"))
        self.assertEqual(hashlib.sha256(c.getpeercert(binary_form=True)).hexdigest(),
                         os.environ["COURTMON_STAFF_TLS_CERT_SHA256"])
        with self.assertRaises(ssl.SSLCertVerificationError):handshake(context,self.cert,"wrong.localhost")
        with self.assertRaises(pilot.StaffPilotError):pilot._tls_context(self.cert,self.tls_key,"0"*64)
        other_cert,other_key=self.root/"other.pem",self.root/"other-key.pem"
        other_pin=tls_fixture(other_cert,other_key,"wrong.localhost")
        with self.assertRaises(pilot.StaffPilotError):pilot._tls_context(other_cert,other_key,other_pin)
        with self.assertRaises(ssl.SSLError):pilot._tls_context(self.cert,other_key,os.environ["COURTMON_STAFF_TLS_CERT_SHA256"])

    def test_actual_wsgi_import_denied_other_user_then_admits_fixed_identity_fixture(self):
        # Actual current OS account is not courtstaff: no DB factory.
        sys.modules.pop("private_staff_run",None)
        with patch("private_staff_pilot.create_app",side_effect=AssertionError("factory reached")):
            with self.assertRaises(pilot.StaffPilotError):importlib.import_module("private_staff_run")
        # Model only fixed service account/tree; actual artifact checks and factory remain real.
        with patch("pwd.getpwuid",return_value=SimpleNamespace(pw_name="courtstaff")),              patch.object(pilot,"DB",self.db),patch.object(pilot,"SIGNER",self.signer),              patch.object(pilot,"CERT",self.cert),patch.object(pilot,"TLS_KEY",self.tls_key),              patch.object(pilot,"_fixed_tree",return_value=True):
            run=importlib.import_module("private_staff_run")
            self.addCleanup(run.app.config["STORE"].close_current)
            self.assertEqual(run.app.test_client().get("/staff",base_url=pilot.ORIGIN).status_code,200)
        sys.modules.pop("private_staff_run",None)

    def test_fixed_tree_and_config_fail_closed(self):
        uid=os.geteuid()
        m=lambda mode,owner=0:SimpleNamespace(st_mode=mode,st_uid=owner,st_nlink=1,st_size=100,st_dev=1)
        tree={p:m(stat.S_IFDIR|0o755) for p in (Path("/"),Path("/var"),Path("/var/lib"),Path("/etc"))}
        tree.update({pilot.STATE:m(stat.S_IFDIR|0o700,uid),pilot.CONFIG:m(stat.S_IFDIR|0o750),
                     pilot.ENV_FILE:m(stat.S_IFREG|0o600)})
        self.assertTrue(pilot._fixed_tree(uid,tree.__getitem__))
        for p in (pilot.STATE,pilot.CONFIG,pilot.ENV_FILE):
            altered={**tree,p:m(stat.S_IFLNK|0o777)}
            self.assertFalse(pilot._fixed_tree(uid,altered.__getitem__))
        kw=dict(platform="linux",uid=uid,user="courtstaff",db=self.db,signer=self.signer)
        self.assertTrue(pilot._safe_config(os.environ,**kw))
        for env in ({"COURTMON_VPS_DEPLOYMENT_STAGE":"licensing-pilot"},
                    {"COURTMON_PRIVATE_STAFF_STAGE":""},{"ADMINCENTER_DB":str(pilot.STATE/"other.sqlite")},
                    {"LICENSE_PRIVATE_KEY":KEY_PATH},{"PUBLIC_BASE_URL":pilot.ORIGIN+":8443"},
                    {"STAFF_MFA_FERNET_KEY":""},{"YOOKASSA_SECRET_KEY":"synthetic-not-allowed"},
                    {"GUNICORN_CMD_ARGS":"--bind 0.0.0.0:8000"}):
            self.assertFalse(pilot._safe_config({**os.environ,**env},**kw))
        self.assertFalse(pilot._safe_config(os.environ,**{**kw,"user":"courtlic"}))
        self.assertFalse(pilot._safe_config(os.environ,**{**kw,"uid":0}))

    def test_owner_support_actual_readonly_page_and_mfa_restart(self):
        app=self.build()
        c=app.test_client()
        self.assertEqual(c.get("/api/staff/me",base_url=pilot.ORIGIN).status_code,401)
        self.assertEqual(self.login(c,self.owner,otp="wrong").status_code,401)
        r=self.login(c,self.owner);self.assertEqual(r.status_code,200)
        self.assertIn("HttpOnly",r.headers["Set-Cookie"]);self.assertIn("Secure",r.headers["Set-Cookie"])
        page=c.get("/staff?month=2027-01",base_url=pilot.ORIGIN)
        self.assertEqual(page.status_code,200);self.assertIn("data-private-readonly",page.text)
        self.assertNotIn('id="owner-tools"',page.text);self.assertNotIn('id="mail-import"',page.text)
        self.assertEqual(c.get("/api/staff/payments",base_url=pilot.ORIGIN).status_code,200)
        app.config["STORE"].close_current()
        restarted=self.build()
        other=restarted.test_client()
        self.assertEqual(self.login(other,self.owner).status_code,401) # same TOTP after restart
        self.assertEqual(self.login(other,self.support).status_code,200)
        self.assertEqual(other.get("/api/staff/payments",base_url=pilot.ORIGIN).status_code,403)
        self.assertEqual(other.get("/api/staff/audit",base_url=pilot.ORIGIN).status_code,403)
        self.assertNotIn('id="mail-import"',other.get("/staff",base_url=pilot.ORIGIN).text)

    def test_https_exact_origin_forwarding_and_csrf(self):
        c=self.build().test_client()
        for args in ({"base_url":"http://"+pilot.HOST},{"base_url":pilot.ORIGIN+":8443"},
                     {"base_url":"https://other.localhost"},
                     {"base_url":pilot.ORIGIN,"environ_overrides":{"REMOTE_ADDR":"192.0.2.1"}},
                     {"base_url":pilot.ORIGIN,"headers":{"X-Forwarded-Proto":"https"}},
                     {"base_url":pilot.ORIGIN,"headers":{"Forwarded":"for=127.0.0.1"}},
                     {"base_url":pilot.ORIGIN,"headers":{"Authorization":"Bearer synthetic"}}):
            self.assertEqual(c.get("/staff",**args).status_code,404)
        self.assertEqual(self.login(c,self.owner,origin="https://other.localhost").status_code,403)
        self.assertEqual(self.login(c,self.owner).status_code,200)
        csrf=self.csrf(c);p="/api/staff/logout"
        self.assertEqual(c.post(p,base_url=pilot.ORIGIN,headers={"Origin":pilot.ORIGIN},json={}).status_code,401)
        self.assertEqual(c.post(p,base_url=pilot.ORIGIN,headers={"Origin":"http://"+pilot.HOST,"X-Court-Staff-CSRF":csrf},json={}).status_code,403)
        self.assertEqual(c.post(p,base_url=pilot.ORIGIN,headers={"Origin":pilot.ORIGIN,"X-Court-Staff-CSRF":csrf},json={}).status_code,200)

    def test_all_mutations_and_nonstaff_routes_blocked(self):
        c=self.build().test_client();self.assertEqual(self.login(c,self.owner).status_code,200)
        account=c.get("/api/staff/accounts",base_url=pilot.ORIGIN).json["accounts"][0]
        aid=account["id"];h={"Origin":pilot.ORIGIN,"X-Court-Staff-CSRF":self.csrf(c)}
        for path in (f"/api/staff/accounts/{aid}/license","/api/staff/reports/import-email",
                     "/api/staff/reports/synthetic/status","/api/activate","/api/license",
                     "/api/account/register","/api/account/checkout","/api/webhook/payment","/pay/synthetic/create"):
            self.assertEqual(c.post(path,base_url=pilot.ORIGIN,headers=h,json={}).status_code,404)
        for path in ("/api/health","/api/pubkey","/account","/pay/synthetic","/static/account_cabinet.js"):
            self.assertEqual(c.get(path,base_url=pilot.ORIGIN).status_code,404)
        self.assertEqual(c.get(f"/api/staff/accounts/{aid}",base_url=pilot.ORIGIN).json["paid_until"],account["paid_until"])

    def test_marker_payment_and_wal_rejected_without_overwrite(self):
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("UPDATE _courtmon_private_staff_marker SET kind='wrong'")
        with self.assertRaises(pilot.StaffPilotError):self.build()
        with closing(sqlite3.connect(self.db)) as db,db:
            db.execute("UPDATE _courtmon_private_staff_marker SET kind=?",(pilot.MARKER,))
        wal=Path(str(self.db)+"-wal");private_write(wal,b"foreign")
        with self.assertRaises(pilot.StaffPilotError):self.build()
        self.assertEqual(wal.read_bytes(),b"foreign");wal.unlink()
        with closing(sqlite3.connect(self.db)) as db,db:
            firm=db.execute("SELECT id FROM firms").fetchone()[0]
            db.execute("INSERT INTO payments(firm_id,provider,ext_id) VALUES(?, 'synthetic', 'synthetic-other')",(firm,))
        with self.assertRaises(pilot.StaffPilotError):self.build()

    def test_service_and_gunicorn_static_and_existing_licensing_preflight(self):
        import private_staff_gunicorn as g
        self.assertEqual(g.bind,"127.0.0.1:8443");self.assertEqual(g.workers,1)
        self.assertEqual(g.forwarded_allow_ips,"");self.assertEqual(g.secure_scheme_headers,{})
        self.assertFalse(g.proxy_protocol);self.assertIsNone(g.accesslog)
        unit=(Path(pilot.__file__).parent/"deploy/courtstaff-pilot.service.example").read_text()
        for line in ("User=courtstaff","Group=courtstaff","ReadWritePaths=/var/lib/courtstaff",
                     "InaccessiblePaths=/var/lib/courtlic /etc/courtlic /opt/courtlic",
                     "IPAddressDeny=any","IPAddressAllow=127.0.0.1/32","Restart=no"):
            self.assertIn(line,unit)
        env={"COURTMON_VPS_DEPLOYMENT_STAGE":"licensing-pilot","COURTMON_LICENSE_MODE":"production",
             "ADMINCENTER_DB":DB_PATH,"LICENSE_PRIVATE_KEY":KEY_PATH,
             "PUBLIC_BASE_URL":"https://license.synthetic-courtmonitor.ru","STAFF_DASHBOARD_ENABLED":"1"}
        def no_probe(*args):raise AssertionError("no metadata probe after forbidden staff config")
        self.assertIn("STAFF_DASHBOARD_FORBIDDEN",assess(env,platform="linux",uid=1000,service_user="courtlic",probe=no_probe).errors)


if __name__=="__main__":
    unittest.main()
