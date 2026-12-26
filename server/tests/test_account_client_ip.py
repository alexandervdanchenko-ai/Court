"""Offline-only Flask request context tests for account client identity."""
import unittest
from flask import Flask
from werkzeug.exceptions import BadRequest
from admincenter.account_client_ip import account_client_ip

class Identity(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)

    def check(self, peer, header=None, enabled=False, others=None):
        self.app.config["COURTMON_TRUST_LOCAL_CLIENT_IP"] = enabled
        headers = dict(others or {})
        if header is not None:
            headers["X-CourtMonitor-Client-IP"] = header
        with self.app.test_request_context("/", headers=headers,
                                           environ_overrides={"REMOTE_ADDR": peer}):
            return account_client_ip()

    def test_default_no_trust(self):
        self.assertEqual(self.check("127.0.0.1", "192.0.2.1"), "127.0.0.1")

    def test_shared_local_proxy_distinct_identities(self):
        self.assertEqual(self.check("127.0.0.1", "192.0.2.1", True), "192.0.2.1")
        self.assertEqual(self.check("127.0.0.1", "192.0.2.2", True), "192.0.2.2")

    def test_untrusted_peer_and_generic_headers(self):
        self.assertEqual(self.check("192.0.2.3", "192.0.2.1", True,
                         {"X-Forwarded-For":"192.0.2.2", "Forwarded":"for=192.0.2.2"}), "192.0.2.3")

    def test_other_local_address_not_trusted(self):
        self.assertEqual(self.check("127.0.0.2", "192.0.2.1", True), "127.0.0.2")

    def test_generic_forwarding_ignored(self):
        self.assertEqual(self.check("::1", "2001:0db8:0:0::1", True,
                         {"X-Forwarded-For":"192.0.2.2"}), "2001:db8::1")

    def test_mapped_ipv4_canonical(self):
        self.assertEqual(self.check("::ffff:127.0.0.1", "::ffff:192.0.2.1", True), "192.0.2.1")

    def test_missing_and_invalid_trusted_header_rejected(self):
        for h in (None, "", "192.0.2.1:80", "192.0.2.1, 192.0.2.2",
                  "192.0.2.1 ", "fe80::1%test", "example.invalid", "x"*46):
            with self.subTest(value=h):
                with self.assertRaises(BadRequest):
                    self.check("127.0.0.1", h, True)

    def test_invalid_configuration_does_not_confer_trust(self):
        self.assertEqual(self.check("127.0.0.1", "192.0.2.1", "1"), "127.0.0.1")

    def test_registration_route_uses_boundary_identity(self):
        from unittest.mock import patch
        from admincenter import accounts
        self.app.config["COURTMON_TRUST_LOCAL_CLIENT_IP"] = True
        with patch.object(accounts, "Accounts") as model:
            model.return_value.challenge.return_value = None
            accounts.register_accounts(self.app, object(), mailer=lambda *_: None)
            client = self.app.test_client()
            for peer, header, expected in (("127.0.0.1", "192.0.2.1", "192.0.2.1"),
                                            ("127.0.0.1", "192.0.2.2", "192.0.2.2"),
                                            ("192.0.2.3", "192.0.2.1", "192.0.2.3")):
                reply=client.post("/api/account/register",
                                  json={"email":"fixture@example.invalid"},
                                  headers={"X-CourtMonitor-Client-IP":header},
                                  environ_overrides={"REMOTE_ADDR":peer})
                self.assertEqual(reply.status_code, 202)
                model.return_value.challenge.assert_called_with(
                    "fixture@example.invalid", "register", expected, acceptance=None)
            before=model.return_value.challenge.call_count
            reply=client.post("/api/account/register", json={"email":"fixture@example.invalid"},
                              environ_overrides={"REMOTE_ADDR":"127.0.0.1"})
            self.assertEqual(reply.status_code, 400)
            self.assertEqual(model.return_value.challenge.call_count, before)
