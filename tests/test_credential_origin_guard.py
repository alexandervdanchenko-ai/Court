"""Local synthetic security tests: fake credentials, fake CDP, no browser/network."""
import unittest
from unittest.mock import patch, MagicMock

from courtmon import gas

GOOD = "https://esia.gosuslugi.ru"
DONE = {"stage": "logged", "origin": "https://ej.sudrf.ru"}
PASSWORD = {"stage": "password", "origin": GOOD, "hasLogin": True, "loginVal": ""}
OTP = {"stage": "otp", "origin": GOOD, "n": 6}
CFG = {"login": "synthetic-login", "password": "synthetic-password", "totp": "synthetic-key"}


class FakeTab:
    def __init__(self, stages, object_results=None, click=True, object_call_error=False):
        self.stages = iter(stages)
        self.objects = iter(object_results or ["object-login", "object-password"])
        self.methods = []
        self.evals = []
        self.click = click
        self.object_call_error = object_call_error

    def eval(self, expr, **kw):
        self.evals.append(expr)
        if expr == gas.STAGE_JS:
            return next(self.stages)
        return self.click

    def call(self, method, **kw):
        self.methods.append((method, kw))
        if method == "Runtime.evaluate":
            oid = next(self.objects, None)
            return {"result": {"objectId": oid}} if oid else {"result": {"value": None}}
        if method == "Runtime.callFunctionOn":
            if self.object_call_error:
                raise RuntimeError("stale object synthetic")
            return {"result": {"value": True}}
        return {}


class CredentialOriginTests(unittest.TestCase):
    def login(self, tab, cfg=None):
        with patch.object(gas.time, "sleep"), patch.object(gas, "totp", return_value="123456"):
            return gas.login_loop(tab, CFG if cfg is None else cfg, timeout=1)

    def test_password_stage_wrong_origins_never_send_secrets(self):
        for origin in ("http://esia.gosuslugi.ru", "https://evil-esia.gosuslugi.ru",
                       "https://esia.gosuslugi.ru.invalid", "https://esia.gosuslugi.ru:444",
                       "https://gosuslugi.ru", "null", None):
            with self.subTest(origin=origin):
                tab = FakeTab([dict(PASSWORD, origin=origin), DONE])
                ok, msg = self.login(tab)
                self.assertFalse(ok)
                self.assertIn("вручную", msg)
                self.assertEqual(tab.methods, [])

    def test_otp_wrong_origin_never_generates_or_types_code(self):
        tab = FakeTab([dict(OTP, origin="https://example.invalid"), DONE])
        with patch.object(gas, "totp", return_value="123456") as totp, patch.object(gas.time, "sleep"):
            self.assertFalse(gas.login_loop(tab, CFG, timeout=1)[0])
        totp.assert_not_called()
        self.assertEqual(tab.methods, [])

    def test_fake_logout_and_ej_login_denied(self):
        for stage in ("logged", "ej-login"):
            tab = FakeTab([{"stage": stage, "origin": "https://example.invalid"}, DONE])
            self.assertFalse(self.login(tab)[0])
            self.assertEqual(tab.methods, [])
            self.assertEqual(tab.evals, [gas.STAGE_JS])

    def test_verified_input_object_and_submission(self):
        tab = FakeTab([PASSWORD, DONE])
        self.assertTrue(self.login(tab)[0])
        names = [name for name, _ in tab.methods]
        self.assertEqual(names, ["Runtime.evaluate", "Runtime.callFunctionOn", "Runtime.releaseObject"] * 2)
        resolves = [params for method, params in tab.methods if method == "Runtime.evaluate"]
        self.assertIn(GOOD, resolves[0]["expression"])
        self.assertNotIn(CFG["login"], resolves[0]["expression"])
        self.assertNotIn(CFG["password"], resolves[1]["expression"])
        sent = [params for method, params in tab.methods if method == "Runtime.callFunctionOn"]
        self.assertEqual(sent[0]["objectId"], "object-login")
        self.assertEqual(sent[1]["objectId"], "object-password")
        self.assertEqual(sent[0]["arguments"][0]["value"], CFG["login"])
        self.assertEqual(sent[1]["arguments"][0]["value"], CFG["password"])
        self.assertTrue(any("location.origin" in e and "all.length !== 1" in e for e in tab.evals[1:-1]))

    def test_redirect_before_input_resolution_never_passes_secret(self):
        tab = FakeTab([PASSWORD, DONE], object_results=[None])
        self.assertFalse(self.login(tab)[0])
        self.assertEqual([x[0] for x in tab.methods], ["Runtime.evaluate"])

    def test_redirect_destroys_bound_object_no_fallback_global_typing(self):
        tab = FakeTab([PASSWORD, DONE], object_call_error=True)
        self.assertFalse(self.login(tab)[0])
        self.assertEqual([x[0] for x in tab.methods], ["Runtime.evaluate", "Runtime.callFunctionOn", "Runtime.releaseObject"])
        self.assertEqual(tab.evals, [gas.STAGE_JS])

    def test_redirect_during_code_stops_remaining_digits(self):
        tab = FakeTab([OTP, DONE], object_results=["first", None])
        self.assertFalse(self.login(tab)[0])
        sent = [p for m, p in tab.methods if m == "Runtime.callFunctionOn"]
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["arguments"][0]["value"], "1")

    def test_all_otp_digits_bound_to_distinct_objects(self):
        tab = FakeTab([OTP, DONE], object_results=[str(i) for i in range(6)])
        self.assertTrue(self.login(tab)[0])
        sent = [p for m, p in tab.methods if m == "Runtime.callFunctionOn"]
        self.assertEqual([p["arguments"][0]["value"] for p in sent], list("123456"))
        self.assertEqual([p["objectId"] for p in sent], [str(i) for i in range(6)])

    def test_submit_guard_failure_stops(self):
        tab = FakeTab([PASSWORD, DONE], click=False)
        self.assertFalse(self.login(tab)[0])
        self.assertTrue(all("location.origin" in e for e in tab.evals[1:]))

    def test_no_readback_of_otp_values_in_stage(self):
        self.assertNotIn("filled:", gas.STAGE_JS)
        self.assertIn("origin: location.origin", gas.STAGE_JS)


if __name__ == "__main__":
    unittest.main()
