"""Offline structural checks; no proxy, service, network or real credentials."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAGMENT = ROOT / "deploy/courtmon-commercial-owner-private.locations.conf.example"
UNIT = ROOT / "deploy/courtmon-commercial-account.service.example"
METHOD_GATE = ROOT / "deploy/courtmon-commercial-owner-private.method-gate.conf.example"

EXPECTED = {
    "/account": "GET",
    "/account/verify": "GET",
    "/account/reset": "GET",
    "/static/account.css": "GET",
    "/static/account_cabinet.js": "GET",
    "/static/account_challenge.js": "GET",
    "/api/account/me": "GET",
    "/api/account/orders": "GET",
    "/api/account/register": "POST",
    "/api/account/verify": "POST",
    "/api/account/reset": "POST",
    "/api/account/reset/complete": "POST",
    "/api/account/browser/login": "POST",
    "/api/account/logout": "POST",
    "/api/account/desktop/login": "POST",
    "/api/account/desktop/lease": "POST",
    "/api/account/desktop/revoke": "POST",
    "/api/account/desktop/release": "POST",
    "/api/account/desktop/support/reports": "POST",
}


def locations(text):
    """Parse only location blocks in this intentionally simple review fragment."""
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    result = {}
    pos = 0
    while True:
        match = re.search(r"location\s+([^{}]+?)\s*\{", code[pos:])
        if match is None:
            break
        start = pos + match.end()
        key = match.group(1).strip()
        depth = 1
        i = start
        while i < len(code) and depth:
            if code[i] == "{":
                depth += 1
            elif code[i] == "}":
                depth -= 1
            i += 1
        if depth or key in result:
            raise ValueError("Invalid/duplicate location")
        result[key] = code[start:i-1]
        pos = i
    return code, result


class OwnerPrivateProxyTests(unittest.TestCase):
    def setUp(self):
        self.code, self.locations = locations(FRAGMENT.read_text(encoding="utf-8"))

    def test_exact_allowlist_and_deny_all_as_shipped(self):
        proxied = {k:v for k,v in self.locations.items() if "proxy_pass" in v}
        self.assertEqual(set(proxied), {"= "+p for p in EXPECTED})
        for path, method in EXPECTED.items():
            body = proxied["= "+path]
            self.assertIn("satisfy all;", body)
            self.assertRegex(body,r"(?m)^\s*deny all;")
            self.assertIn("limit_except "+method+" { deny all; }",body)
            self.assertNotRegex(body,r"(?m)^\s*allow\s+")
            self.assertEqual(body.count("proxy_pass "),1)
            self.assertIn("proxy_pass http://127.0.0.1:8001;",body)
            self.assertIn("access_log off;",body)
            self.assertIn("proxy_cache off;",body)
            self.assertIn("proxy_store off;",body)
        self.assertEqual(self.code.count("proxy_pass "),len(EXPECTED))

    def test_fixed_host_no_forwarded_identity_or_dynamic_proxy(self):
        for path in EXPECTED:
            body=self.locations["= "+path]
            self.assertIn("proxy_set_header Host courtmonitor.ru;",body)
            self.assertIn("proxy_set_header X-Forwarded-Proto https;",body)
            for name in ("X-Forwarded-For","X-Real-IP","Forwarded","X-Forwarded-Host",
                         "X-Forwarded-Port","X-Forwarded-Prefix"):
                self.assertIn(f'proxy_set_header {name} "";',body)
        self.assertNotIn("$http_",self.code)
        self.assertNotIn("$proxy_add_x_forwarded_for",self.code)
        self.assertNotRegex(self.code,r"proxy_pass\s+\$")

    def test_unknown_account_paths_closed_and_no_other_vhost_changes(self):
        self.assertEqual(self.locations["^~ /account/"].strip(),"return 404;")
        self.assertEqual(self.locations["^~ /api/account/"].strip(),"return 404;")
        self.assertEqual(set(self.locations),{"= "+p for p in EXPECTED}|
                         {"^~ /account/","^~ /api/account/"})
        self.assertNotRegex(self.code,r"(?m)^\s*(server\s*\{|listen\s|server_name\s|ssl_certificate\s|include\s|root\s|alias\s)")
        forbidden = ("checkout","autorenew","health","pubkey","staff","webhook",
                     "activate","/api/license","relay","payment-check")
        self.assertFalse(any(token in p for p in EXPECTED for token in forbidden))
        self.assertEqual({p for p in EXPECTED if "support" in p}, {"/api/account/desktop/support/reports"})
        self.assertNotIn("/api/account/login",EXPECTED)
        self.assertNotIn("location / {",self.code)

    def test_only_three_html_locations_override_inherited_static_headers(self):
        html={"/account","/account/verify","/account/reset"}
        expected={
            'add_header X-Content-Type-Options "nosniff" always;',
            'add_header X-Frame-Options "DENY" always;',
            'add_header Referrer-Policy "no-referrer" always;',
            'add_header Permissions-Policy "camera=(), microphone=(), geolocation=(), payment=(), usb=()" always;',
            'add_header Cross-Origin-Resource-Policy "same-origin" always;',
            'add_header X-Robots-Tag "noindex, nofollow" always;',
            'add_header Cache-Control $courtmonitor_static_cache always;',
        }
        for path in EXPECTED:
            body=self.locations["= "+path]
            lines={line.strip() for line in body.splitlines() if line.strip().startswith("add_header ")}
            self.assertEqual(lines, expected if path in html else set())
        self.assertNotIn("add_header Content-Security-Policy",self.code)
        self.assertNotIn("proxy_hide_header",self.code)
        self.assertNotIn("unsafe-inline",self.code)
        self.assertNotIn("add_header_inherit",self.code)

    def test_exact_tls_server_method_gate_review(self):
        gate="\n".join(line for line in METHOD_GATE.read_text(encoding="utf-8").splitlines()
                       if line.strip() and not line.lstrip().startswith("#"))
        self.assertIn('set $courtmonitor_owner_method_allowed 0;',gate)
        self.assertIn('set $courtmonitor_owner_request "$request_method:$uri";',gate)
        self.assertIn('if ($request_method ~ "^(GET|HEAD)$") { set $courtmonitor_owner_method_allowed 1; }',gate)
        self.assertIn('if ($courtmonitor_owner_method_allowed = 0) { return 405; }',gate)
        m=re.search(r'if \(\$courtmonitor_owner_request ~ "([^"]+)"\) \{ set \$courtmonitor_owner_method_allowed 1; \}',gate)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1),
            "^POST:/api/account/(register|verify|reset|reset/complete|browser/login|logout|desktop/(login|lease|revoke|release|support/reports))$")
        regex=re.compile(m.group(1))
        post={p for p,method in EXPECTED.items() if method=="POST"}
        self.assertEqual(len(post),11)
        for path in EXPECTED:
            self.assertEqual(regex.fullmatch("POST:"+path) is not None,path in post)
        for path in ("/","/account","/api/account/register/","/api/account/checkout",
                     "/api/account/autorenew","/api/account/desktop/payment-check","/api/webhook/payment",
                     "/api/staff/login","/pay/example","/api/account/login","/api/account/Register",
                     "/api/account/support/reports","/api/account/desktop/support/mail-ticket",
                     "/api/account/desktop/support/reports/"):
            self.assertIsNone(regex.fullmatch("POST:"+path))
        for method in ("PUT","PATCH","DELETE","OPTIONS","TRACE","CONNECT"):
            for path in post:
                self.assertIsNone(regex.fullmatch(method+":"+path))
        self.assertNotIn("proxy_pass",gate)
        self.assertNotIn("allow all",gate)
        self.assertNotRegex(gate,r'(?m)^\s*(server\s*\{|listen\s|include\s)')
        self.assertEqual(gate.count("set $courtmonitor_owner_method_allowed 1;"),2)

    def test_support_owner_only_keeps_existing_post_profile(self):
        # Same exact closed-default behavior as the existing desktop POST location.
        actual = self.locations['= /api/account/desktop/support/reports']
        self.assertEqual(actual, self.locations['= /api/account/desktop/release'])
        self.assertIn('client_max_body_size 8k;', actual)
        self.assertNotIn('proxy_set_header Authorization', actual)
        self.assertNotIn('allow all', actual)

    def test_existing_unit_loopback_and_independence_preserved(self):
        unit=UNIT.read_text(encoding="utf-8")
        self.assertIn("User=courtmon-commercial",unit)
        self.assertIn("--bind 127.0.0.1:8001 run_commercial:app",unit)
        self.assertIn("InaccessiblePaths=-/var/lib/courtlic -/etc/courtlic",unit)
        self.assertIn("ExecStartPre=",unit)
        self.assertIn("ProtectSystem=strict",unit)
        self.assertNotIn("[Install]",unit)


if __name__=="__main__":
    unittest.main()
