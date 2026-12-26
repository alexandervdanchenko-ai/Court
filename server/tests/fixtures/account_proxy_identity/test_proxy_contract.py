"""Static offline fixture contract; never reads or edits system configuration."""
from pathlib import Path
import re
import unittest

HERE = Path(__file__).resolve().parent
BASE = (HERE / "baseline.fixture.conf").read_text(encoding="utf-8")
CANDIDATE = (HERE / "candidate.fixture.conf").read_text(encoding="utf-8")
INSERT = "            proxy_set_header X-CourtMonitor-Client-IP $remote_addr;\n"
ANCHOR = "            proxy_pass http://127.0.0.1:19881;"
COUNT = 3

def validate_fixture(text):
    # This is deliberately an exact synthetic fixture contract, not an nginx
    # parser, deployment tool, transformer of unknown vhosts, or proof of
    # effective production config. Changes in any other line fail the test.
    if text != BASE.replace(ANCHOR, INSERT + ANCHOR):
        return False
    if text.count(INSERT) != COUNT or text.count(ANCHOR) != COUNT:
        return False
    if text.replace(INSERT, "") != BASE:
        return False
    if re.search(r"(?m)^\s*(set_real_ip_from|real_ip_header|real_ip_recursive|include|upstream)\b", text):
        return False
    if "proxy_protocol" in text or "$http_x_courtmonitor_client_ip" in text:
        return False
    return True

class ProxyContract(unittest.TestCase):
    def test_exact_candidate(self):
        self.assertTrue(validate_fixture(CANDIDATE))

    def test_preexisting_rules_byte_preserved(self):
        self.assertEqual(CANDIDATE.replace(INSERT, ""), BASE)
        for marker in ('allow 192.0.2.10;', 'deny all;', 'limit_except POST',
                       'limit_except GET', 'Content-Security-Policy', 'location / { return 404; }'):
            self.assertEqual(BASE.count(marker), CANDIDATE.count(marker))

    def test_each_proxy_location_owns_header(self):
        blocks = CANDIDATE.split("location = ")[1:]
        self.assertEqual(len(blocks), COUNT)
        for block in blocks:
            self.assertEqual(block.count(INSERT), 1)
            self.assertEqual(block.count(ANCHOR), 1)
            self.assertIn('proxy_set_header Host fixture.invalid;', block)

    def test_missing_or_duplicate_boundary_rejected(self):
        self.assertFalse(validate_fixture(CANDIDATE.replace(INSERT, "", 1)))
        self.assertFalse(validate_fixture(CANDIDATE.replace(INSERT, INSERT*2, 1)))

    def test_wrong_boundary_value_rejected(self):
        for value in ("$http_x_courtmonitor_client_ip", "$http_x_forwarded_for",
                      "$proxy_add_x_forwarded_for", '"192.0.2.1"'):
            with self.subTest(value=value):
                self.assertFalse(validate_fixture(CANDIDATE.replace("$remote_addr", value, 1)))

    def test_alternate_backend_rejected(self):
        self.assertFalse(validate_fixture(CANDIDATE.replace("127.0.0.1:19881", "192.0.2.1:19881", 1)))

    def test_rewritten_client_address_authority_rejected(self):
        for option in ("real_ip_header X-Forwarded-For;", "set_real_ip_from 192.0.2.0/24;",
                       "include unknown.conf;", "real_ip_recursive on;"):
            with self.subTest(option=option):
                self.assertFalse(validate_fixture(CANDIDATE.replace("http {", "http {\n    "+option, 1)))

    def test_unrelated_route_or_gate_changes_rejected(self):
        for change in (("allow 192.0.2.10;", "allow all;"),
                       ("limit_except POST", "limit_except GET"),
                       ("default-src 'none'", "default-src *"),
                       ("location / { return 404; }", "location / { return 200; }")):
            with self.subTest(change=change):
                self.assertFalse(validate_fixture(CANDIDATE.replace(*change, 1)))

    def test_no_generic_forwarding_authority(self):
        self.assertEqual(CANDIDATE.count('proxy_set_header X-Forwarded-For "";'), COUNT)
        self.assertEqual(CANDIDATE.count('proxy_set_header Forwarded "";'), COUNT)
        self.assertNotIn("$http_", CANDIDATE)
