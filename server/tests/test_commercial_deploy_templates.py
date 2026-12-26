"""Offline structural checks for uninstalled commercial stage review examples."""
import re
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
UNIT=ROOT/"deploy/courtmon-commercial-account.service.example"
NGINX=ROOT/"deploy/courtmon-commercial-account.nginx.conf.example"

class Templates(unittest.TestCase):
    def setUp(self):
        self.unit=UNIT.read_text(encoding="utf-8")
        self.nginx=NGINX.read_text(encoding="utf-8")
    def test_unit_separate_and_hardened(self):
        for line in ("User=courtmon-commercial","Group=courtmon-commercial",
          "WorkingDirectory=/opt/courtmon-commercial/server","EnvironmentFile=/etc/courtmon-commercial/account-stage.env",
          "UMask=0077","LimitCORE=0","ReadWritePaths=/var/lib/courtmon-commercial",
          "ProtectSystem=strict","ProtectHome=true","NoNewPrivileges=true",
          "InaccessiblePaths=-/var/lib/courtlic -/etc/courtlic","Restart=no",
          "CapabilityBoundingSet=","RestrictSUIDSGID=true"):
            with self.subTest(line=line): self.assertIn(line,self.unit.splitlines())
        self.assertIn("ExecStartPre=/opt/courtmon-commercial/.venv/bin/python /opt/courtmon-commercial/server/deploy_commercial_preflight.py",self.unit)
        self.assertIn("ExecStart=/opt/courtmon-commercial/.venv/bin/gunicorn --workers 2 --bind 127.0.0.1:8001 run_commercial:app",self.unit)
        self.assertNotIn("[Install]",self.unit)
        self.assertNotIn("Environment=",self.unit)
        self.assertNotIn("run:app",self.unit)
    def test_proxy_default_closed_and_fixed_origin(self):
        for line in ("listen 127.0.0.1:8443 ssl;","server_name commercial-account.example.invalid;",
                      "ssl_certificate /__REVIEWED_TLS_CERT_PATH__;","ssl_certificate_key /__REVIEWED_TLS_KEY_PATH__;",
                      "ssl_protocols TLSv1.2 TLSv1.3;","deny all;","access_log off;",
                      'proxy_set_header X-Forwarded-For "";','proxy_set_header X-Real-IP "";',
                      'proxy_set_header Forwarded "";','proxy_set_header X-Forwarded-Host "";'):
            with self.subTest(line=line):self.assertIn(line,self.nginx)
        self.assertNotRegex(self.nginx,r"(?m)^\s*allow\s+")
        self.assertNotIn("$http_",self.nginx)
        self.assertNotIn("$proxy_add_x_forwarded_for",self.nginx)
        self.assertIn("location / { return 404; }",self.nginx)
    def test_exact_proxy_allowlist_and_methods(self):
        matches=re.findall(r"location = (\S+) \{\s*limit_except (GET(?: POST)?|POST) \{ deny all; \}\s*proxy_pass (\S+);\s*\}",self.nginx)
        expected={"/api/health":"GET","/api/pubkey":"GET","/account":"GET","/account/reset":"GET","/static/account.css":"GET","/static/account_cabinet.js":"GET","/static/account_challenge.js":"GET","/api/account/login":"POST","/api/account/browser/login":"POST","/api/account/desktop/login":"POST","/api/account/desktop/lease":"POST","/api/account/desktop/revoke":"POST","/api/account/desktop/release":"POST","/api/account/me":"GET","/api/account/logout":"POST","/api/account/reset":"POST","/api/account/reset/complete":"POST","/api/account/orders":"GET","/api/account/support/reports":"GET POST","/api/account/desktop/support/reports":"POST"}
        self.assertEqual(len(matches),len(expected))
        self.assertEqual(dict((p,m) for p,m,_ in matches),expected)
        self.assertTrue(all(u=="http://127.0.0.1:8001" for _,_,u in matches))
        self.assertEqual(self.nginx.count("proxy_pass "),len(expected))
        for blocked in ("/api/account/register","/api/account/verify","/account/verify","/staff"):
            self.assertIn("location = "+blocked+" { return 404; }",self.nginx)
        for blocked in ("/api/staff/","/pay/","/api/webhook/"):
            self.assertIn("location ^~ "+blocked+" { return 404; }",self.nginx)
        self.assertFalse(any("checkout" in p or "autorenew" in p or "relay" in p or "bootstrap" in p
                             for p,_,_ in matches))
    def test_no_include_or_dynamic_proxy(self):
        self.assertNotRegex(self.nginx,r"(?m)^\s*include\s")
        self.assertNotIn("proxy_pass $",self.nginx)
        self.assertNotIn("root ",self.nginx)
        self.assertNotIn("alias ",self.nginx)

if __name__=="__main__":unittest.main()
