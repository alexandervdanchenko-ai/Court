"""Synthetic fixtures only: no real bank wire, credential file or systemd."""
from contextlib import nullcontext, redirect_stdout
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "deploy"))
import tochka_adapter_gate as gate

TOKEN = b"synthetic.header.signature"
PEM = b"synthetic-fixture-not-a-certificate"
CREDS = gate.Credentials(TOKEN, "syntheticBusiness", "syntheticMerchant",
                         PEM, hashlib.sha256(PEM).hexdigest())
CUSTOMERS = {"Data": {"Customer": [
    {"customerCode": "syntheticPersonal", "customerType": "Personal"},
    {"customerCode": CREDS.customer, "customerType": "Business"}]}}
RETAILER = {"merchantId": CREDS.merchant, "url": gate.SITE,
            "status": "REG", "isActive": True,
            "paymentModes": ["sbp", "card"], "cashbox": "digitalKassaTochka"}


def response(value=None, code=200):
    conn = Mock()
    resp = conn.getresponse.return_value
    resp.status = code
    resp.headers.get_content_type.return_value = "application/json"
    resp.read.return_value = json.dumps(value).encode("utf-8")
    return conn, resp


class TochkaGateTests(unittest.TestCase):
    def capabilities(self, *connections):
        factory = Mock(side_effect=connections)
        with patch.object(gate, "bank_context", return_value=Mock()), \
                patch.object(gate, "_deadline", side_effect=lambda: nullcontext()):
            result = gate.check_read_only_capabilities(CREDS, connection_factory=factory)
        return result, factory

    def test_exact_pinned_bank_only_context_and_no_repr_secret(self):
        CREDS.validate()
        ctx = Mock()
        with patch.object(gate.ssl, "SSLContext", return_value=ctx) as create, \
                patch.object(gate.ssl, "create_default_context") as defaults:
            self.assertIs(gate.bank_context(CREDS), ctx)
        create.assert_called_once_with(gate.ssl.PROTOCOL_TLS_CLIENT)
        defaults.assert_not_called()
        self.assertEqual(ctx.minimum_version, gate.ssl.TLSVersion.TLSv1_2)
        self.assertTrue(ctx.check_hostname)
        self.assertEqual(ctx.verify_mode, gate.ssl.CERT_REQUIRED)
        ctx.load_verify_locations.assert_called_once_with(cadata=PEM.decode())
        self.assertEqual(repr(CREDS), "<Credentials redacted>")
        for bad in (replace(CREDS, token=b"invalid"), replace(CREDS, token=b"sandbox.jwt.token"),
                    replace(CREDS, merchant=1), replace(CREDS, customer="x&customerCode=y"),
                    replace(CREDS, ca_sha256="0"*64), replace(CREDS, ca_pem=b"changed")):
            with self.assertRaises(gate.Rejected):
                bad.validate()

    def test_two_exact_gets_only_and_redacted_success_not_payment(self):
        one, a = response(CUSTOMERS)
        two, b = response({"Data": {"Retailer": [RETAILER]}})
        value, factory = self.capabilities(one, two)
        self.assertEqual(value, {"business_confirmed": True,
            "retailer_configuration_confirmed": True, "receipt_proven": False,
            "payment_ready": False, "stage": "read_only_complete", "http_status": 200})
        self.assertEqual(factory.call_count, 2)
        for call in factory.call_args_list:
            self.assertEqual(call.args, (gate.HOST, 443))
            self.assertEqual(call.kwargs["timeout"], 8)
        headers = {"Authorization": "Bearer " + TOKEN.decode(),
                   "Accept": "application/json", "Connection": "close"}
        one.request.assert_called_once_with("GET", gate.CUSTOMERS, headers=headers)
        two.request.assert_called_once_with("GET", gate.RETAILERS +
                                          "?customerCode=" + CREDS.customer, headers=headers)
        for conn, resp in ((one, a), (two, b)):
            conn.set_debuglevel.assert_called_once_with(0)
            resp.read.assert_called_once_with(gate.MAX_JSON+1)
            resp.close.assert_called_once()
            conn.close.assert_called_once()
        rendered = json.dumps(value)
        for secret in (CREDS.customer, CREDS.merchant, TOKEN.decode()):
            self.assertNotIn(secret, rendered)

    def test_personal_or_ambiguous_never_requests_retailer(self):
        for rows in ([{"customerCode": CREDS.customer, "customerType": "Personal"}],
                     [{"customerCode": "other", "customerType": "Business"}],
                     [{"customerCode": CREDS.customer, "customerType": "Business"}]*2,
                     [{"customerCode": CREDS.customer, "customerType": "Business"},
                      {"customerCode": CREDS.customer, "customerType": "Personal"}]):
            conn, _ = response({"Data": {"Customer": rows}})
            value, factory = self.capabilities(conn)
            self.assertEqual(factory.call_count, 1)
            self.assertFalse(value["business_confirmed"])
            self.assertFalse(value["retailer_configuration_confirmed"])
            self.assertFalse(value["payment_ready"])

    def test_exact_merchant_scope_and_all_required_capabilities(self):
        for rows in ([{**RETAILER, "merchantId": "other"}], [RETAILER, RETAILER],
                     [{**RETAILER, "url": "https://courtmonitor.ru.example.invalid"}],
                     [{**RETAILER, "status": "PENDING"}], [{**RETAILER, "isActive": 1}],
                     [{**RETAILER, "paymentModes": ["card"]}],
                     [{**RETAILER, "paymentModes": "sbp"}],
                     [{**RETAILER, "cashbox": True}]):
            one, _ = response(CUSTOMERS)
            two, _ = response({"Data": {"Retailer": rows}})
            value, factory = self.capabilities(one, two)
            self.assertEqual(factory.call_count, 2)
            self.assertTrue(value["business_confirmed"])
            self.assertFalse(value["retailer_configuration_confirmed"])
            self.assertFalse(value["receipt_proven"])

    def test_http_and_transport_failure_stops_without_retry_or_body(self):
        for status in (301, 401, 403, 429, 500):
            conn, resp = response({}, code=status)
            value, factory = self.capabilities(conn)
            self.assertEqual(factory.call_count, 1)
            self.assertEqual(value["http_status"], status)
            resp.read.assert_not_called()
            self.assertFalse(value["business_confirmed"])
        conn, resp = response(CUSTOMERS)
        conn.request.side_effect = TimeoutError("synthetic secret")
        value, factory = self.capabilities(conn)
        self.assertEqual(factory.call_count, 1)
        self.assertFalse(value["business_confirmed"])
        self.assertNotIn("synthetic secret", json.dumps(value))
        conn.close.assert_called_once()

    def test_get_rejects_unapproved_query_method_target(self):
        factory = Mock()
        for path in (gate.RETAILERS, gate.RETAILERS+"?customerCode=other",
                     gate.CUSTOMERS+"?redirect=x", "/uapi/acquiring/v1.0/payments",
                     "https://example.invalid"+gate.CUSTOMERS):
            with self.assertRaises(gate.Rejected):
                gate._get(CREDS, path, connection_factory=factory)
        factory.assert_not_called()

    def test_malformed_duplicate_or_non_json_never_trusted(self):
        for raw in (b'{"Data":{},"Data":{}}', b'{"a":NaN}', b"{}", b"x"*(gate.MAX_JSON+1)):
            conn, resp = response(CUSTOMERS)
            resp.read.return_value = raw
            value, factory = self.capabilities(conn)
            self.assertEqual(factory.call_count, 1)
            self.assertFalse(value["business_confirmed"])
        conn, resp = response(CUSTOMERS)
        resp.headers.get_content_type.return_value = "text/html"
        value, factory = self.capabilities(conn)
        self.assertEqual(factory.call_count, 1)
        resp.read.assert_not_called()
        self.assertFalse(value["business_confirmed"])

    def test_runtime_read_metadata_no_actual_files(self):
        for mode, owner, links in ((0o644, 0, 1), (0o400, 999, 1), (0o400, 0, 2)):
            meta = SimpleNamespace(st_mode=stat.S_IFREG|mode, st_uid=owner,
                                   st_nlink=links, st_size=3)
            with patch.object(gate.os, "O_NOFOLLOW", 0x20000, create=True), \
                 patch.object(gate.os, "O_NONBLOCK", 0x4000, create=True), \
                 patch.object(gate.os, "open", return_value=9), \
                 patch.object(gate.os, "fstat", return_value=meta), \
                 patch.object(gate.os, "read") as read, \
                 patch.object(gate.os, "close") as close:
                with self.assertRaises(gate.Rejected):
                    gate._read_credential(8, "api-token", 16, 123)
                read.assert_not_called()
                close.assert_called_once_with(9)
        meta = SimpleNamespace(st_mode=stat.S_IFREG|0o400, st_uid=123,
                               st_nlink=1, st_size=3)
        with patch.object(gate.os, "O_NOFOLLOW", 0x20000, create=True), \
             patch.object(gate.os, "O_NONBLOCK", 0x4000, create=True), \
             patch.object(gate.os, "open", return_value=9) as op, \
             patch.object(gate.os, "fstat", return_value=meta), \
             patch.object(gate.os, "read", side_effect=(b"abc", b"")), \
             patch.object(gate.os, "close"):
            self.assertEqual(gate._read_credential(8, "api-token", 16, 123), b"abc")
        self.assertEqual(op.call_args.kwargs, {"dir_fd": 8})
        self.assertTrue(op.call_args.args[1] & 0x20000)

    def test_wrong_service_identity_or_env_rejects_before_open(self):
        for uid, name, env in (
            (0, "root", {}),
            (123, "courtlic", {"CREDENTIALS_DIRECTORY": gate.CREDENTIALS}),
            (123, "court-tochka", {"CREDENTIALS_DIRECTORY": "/wrong"}),
            (123, "court-tochka", {"CREDENTIALS_DIRECTORY": gate.CREDENTIALS,
                                    "TOCHKA_API_TOKEN": "synthetic"}),
            (123, "court-tochka", {"CREDENTIALS_DIRECTORY": gate.CREDENTIALS,
                                    "SSL_CERT_FILE": "/wrong"})):
            fake_pwd = SimpleNamespace(getpwuid=lambda _: SimpleNamespace(pw_name=name))
            with patch.object(gate.sys, "platform", "linux"), \
                 patch.object(gate.os, "getuid", return_value=uid, create=True), \
                 patch.object(gate.os, "geteuid", return_value=uid, create=True), \
                 patch.dict(sys.modules, {"pwd": fake_pwd}), \
                 patch.dict(os.environ, env, clear=True), \
                 patch.object(gate.os, "open") as op:
                with self.assertRaises(gate.Rejected):
                    gate.read_runtime_credentials()
                op.assert_not_called()

    def test_deadline_restored_and_existing_timer_rejected(self):
        fake = Mock()
        fake.ITIMER_REAL = 0
        fake.SIGALRM = 14
        fake.getitimer.return_value = (0.0, 0.0)
        fake.getsignal.return_value = "prior"
        with patch.object(gate, "signal", fake):
            with self.assertRaises(TimeoutError):
                with gate._deadline():
                    raise TimeoutError("synthetic")
        self.assertEqual([x.args for x in fake.setitimer.call_args_list], [(0, 20.0), (0, 0.0)])
        self.assertEqual(fake.signal.call_args.args, (14, "prior"))
        fake.reset_mock()
        fake.getitimer.return_value = (1.0, 0.0)
        with patch.object(gate, "signal", fake):
            with self.assertRaises(gate.Rejected):
                with gate._deadline():
                    self.fail("unexpected diagnostic")
        fake.signal.assert_not_called()
        fake.setitimer.assert_not_called()

    def test_cli_only_local_preflight_redacted_false_on_invalid_mode(self):
        for argv, code, result in ((["script", "--check"], 0, True),
                                   (["script", "--probe"], 2, False)):
            output = io.StringIO()
            with patch.object(gate.sys, "argv", argv), \
                 patch.object(gate, "read_runtime_credentials", return_value=CREDS) as reader, \
                 patch.object(gate, "bank_context") as ctx, \
                 patch.object(gate, "check_read_only_capabilities") as network, \
                 redirect_stdout(output):
                self.assertEqual(gate.main(), code)
            network.assert_not_called()
            if result:
                reader.assert_called_once()
                ctx.assert_called_once_with(CREDS)
            else:
                reader.assert_not_called()
                ctx.assert_not_called()
            self.assertEqual(json.loads(output.getvalue()), {
                "local_preflight_ready": result, "network_used": False, "payment_ready": False})
        output = io.StringIO()
        with patch.object(gate.sys, "argv", ["script","--check"]), \
             patch.object(gate, "read_runtime_credentials", side_effect=ValueError("synthetic secret")), \
             redirect_stdout(output):
            self.assertEqual(gate.main(), 2)
        self.assertNotIn("synthetic secret", output.getvalue())


if __name__ == "__main__":
    unittest.main()
