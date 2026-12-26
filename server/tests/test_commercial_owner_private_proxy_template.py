"""Offline structural checks; no proxy, service, network or real credentials."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRAGMENT = ROOT / "deploy/courtmon-commercial-owner-private.locations.conf.example"
UNIT = ROOT / "deploy/courtmon-commercial-account.service.example"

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
        forbidden = ("checkout","autorenew","support","health","pubkey","staff","webhook",
                     "activate","/api/license","relay","payment-check")
        self.assertFalse(any(token in p for p in EXPECTED for token in forbidden))
        self.assertNotIn("/api/account/login",EXPECTED)
        self.assertNotIn("location / {",self.code)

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
