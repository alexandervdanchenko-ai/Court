"""Fictional, offline native registration policy tests; no actual account or I/O."""
import hashlib
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from courtmon import account_registration as ACC

EMAIL = "fixture@example.invalid"
TOKEN = "A" * 43
PASSWORD = "fixture-only-password"

def policy_response(version="v2", terms="Fictional registration terms.\n<not HTML>\t", privacy_notice="Fictional privacy notice."):
    def document(text):
        return {"version": version, "text": text, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}
    return {"registration_policy": {"contract":"courtmon-registration/2","terms": document(terms), "privacy_notice": document(privacy_notice)}}

class Client(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.reply = []
        def post(_db, path, body):
            self.calls.append((path, body))
            return self.reply.pop(0)
        self.lic = SimpleNamespace(COMMERCIAL_BUILD=True, server_url=lambda _: "https://fixture.invalid",
                                   _profile_email=lambda x: x, _account_post=post)
        self.patch = patch.object(ACC, "LIC", self.lic)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.response = policy_response()
        self.policy = ACC.parse_registration_policy(self.response)

    def accepted(self):
        return {"policy": self.policy, "terms_accepted": True, "privacy_acknowledged": True}

    def test_exact_preview_no_email_and_no_mutation(self):
        self.reply = [(200, self.response)]
        self.assertEqual(ACC.fetch_registration_policy(), self.policy)
        self.assertEqual(self.calls, [("/api/account/register", {"policy_preview":True})])

    def test_unavailable_preview(self):
        for status in (404, 503):
            self.reply = [(status, {})]
            self.assertIsNone(ACC.fetch_registration_policy())

    def test_tampered_policy_rejected(self):
        self.response["registration_policy"]["terms"]["text"] += " altered"
        self.assertIsNone(ACC.parse_registration_policy(self.response))

    def test_distinct_and_exact_documents(self):
        for bad in (policy_response(terms="same", privacy_notice="same"), policy_response(version=" invalid"),
                    policy_response(terms="\x00"), policy_response(terms=""), policy_response(terms="\r\n")):
            self.assertIsNone(ACC.parse_registration_policy(bad))
        self.assertIsNotNone(self.policy)

    def test_missing_acknowledgement_never_sends(self):
        for opts in ({}, {"policy": self.policy, "terms_accepted": True},
                     {"policy": self.policy, "terms_accepted": 1, "privacy_acknowledged": True}):
            self.assertFalse(ACC.request_challenge(EMAIL, "register", **opts)[0])
            self.assertFalse(ACC.complete_challenge(TOKEN, PASSWORD, "register", **opts)[0])
        self.assertEqual(self.calls, [])

    def test_legacy_and_wrong_contract_fail_closed(self):
        data = self.response["registration_policy"]
        variants = [
            {"registration_policy": {"offer": data["terms"], "consent": data["privacy_notice"]}},
            {"registration_policy": {**data,"contract":"courtmon-registration/1"}},
            {"registration_policy": {**data,"extra":True}},
            {"registration_policy": {**data,"privacy_notice":{**data["privacy_notice"],"sha256":"0"*64}}},
        ]
        for malformed in variants:
            self.assertIsNone(ACC.parse_registration_policy(malformed))
        self.assertFalse(ACC.request_challenge(EMAIL,"register",policy=self.policy,privacy_acknowledged=True)[0])
        self.assertFalse(ACC.request_challenge(EMAIL,"register",policy=self.policy,terms_accepted=True,privacy_acknowledged=1)[0])
        self.assertEqual(self.calls,[])

    def test_exact_request_body(self):
        self.reply = [(202, {"ok":True})]
        self.assertTrue(ACC.request_challenge(EMAIL, "register", **self.accepted())[0])
        result = self.calls[0][1]
        self.assertEqual(result["email"], EMAIL)
        self.assertEqual(result["acceptance"], {"contract":"courtmon-registration/2", **{key: {("accepted" if key=="terms" else "acknowledged"):True, "version":self.response["registration_policy"][key]["version"],
                  "sha256":self.response["registration_policy"][key]["sha256"]} for key in ("terms","privacy_notice")}})

    def test_verify_reacquires_policy_then_sends(self):
        self.reply = [(200,self.response),(200,{"ok":True})]
        self.assertTrue(ACC.complete_challenge(TOKEN, PASSWORD, "register", **self.accepted())[0])
        self.assertEqual([x[0] for x in self.calls], ["/api/account/register", "/api/account/verify"])
        self.assertEqual(self.calls[0][1], {"policy_preview":True})
        self.assertEqual(self.calls[1][1]["token"], TOKEN)
        self.assertEqual(set(self.calls[1][1]), {"token","password","acceptance"})

    def test_stale_or_missing_preview_does_not_send_verify(self):
        for status,response in ((200,policy_response("v3")), (503,{})):
            self.calls.clear()
            self.reply = [(status,response)]
            self.assertFalse(ACC.complete_challenge(TOKEN,PASSWORD,"register",**self.accepted())[0])
            self.assertEqual(self.calls, [("/api/account/register",{"policy_preview":True})])

    def test_race_rejected_by_server_no_automatic_retry(self):
        self.reply = [(200,self.response),(400,{"error":"Fictional policy mismatch"})]
        self.assertFalse(ACC.complete_challenge(TOKEN,PASSWORD,"register",**self.accepted())[0])
        self.assertEqual(len(self.calls),2)

    def test_explicit_invitation_and_reset_no_invented_acceptance(self):
        for purpose,path in (("owner_register","/api/account/register"),("reset","/api/account/reset")):
            self.calls.clear()
            self.reply=[(202,{"ok":True}),(200,{"ok":True})]
            self.assertTrue(ACC.request_challenge(EMAIL,purpose)[0])
            self.assertTrue(ACC.complete_challenge(TOKEN,PASSWORD,purpose)[0])
            self.assertEqual(self.calls[0],(path,{"email":EMAIL}))
            self.assertEqual(self.calls[1][1],{"token":TOKEN,"password":PASSWORD})
        self.calls.clear()
        self.assertFalse(ACC.request_challenge(EMAIL,"owner_register",**self.accepted())[0])
        self.assertEqual(self.calls,[])

# Native widget coverage, only when existing Qt dependency is available.
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

@unittest.skipIf(QApplication is None, "native Qt not installed in this fixture environment")
class Dialog(unittest.TestCase):
    def setUp(self):
        import sys
        from types import ModuleType
        from courtmon import ui_account_registration as UI
        self.qt = QApplication.instance() or QApplication([])
        self.calls = []
        self.reply = []
        def post(_db, path, body):
            self.calls.append((path, body))
            return self.reply.pop(0)
        lic = SimpleNamespace(COMMERCIAL_BUILD=True, server_url=lambda _: "https://fixture.invalid",
                              _profile_email=lambda x: x, _profile_matches=lambda *_a, **_kw: True,
                              _account_post=post)
        for obj in (ACC, UI):
            p = patch.object(obj, "LIC", lic)
            p.start()
            self.addCleanup(p.stop)
        worker = ModuleType("courtmon.ui_jobs")
        worker.start = lambda fn, **_kw: fn()
        p = patch.dict(sys.modules, {"courtmon.ui_jobs": worker})
        p.start()
        self.addCleanup(p.stop)
        import courtmon
        p = patch.object(courtmon, "ui_jobs", worker, create=True)
        p.start()
        self.addCleanup(p.stop)
        self.dlg = UI.EmailChallengeDialog(object(), "register", EMAIL)
        self.addCleanup(self.dlg.close)
        self.response = policy_response()

    def drain(self):
        for _ in range(6):
            self.qt.processEvents()

    def accept_both(self):
        self.dlg.policy_checks["terms"].setChecked(True)
        self.dlg.policy_checks["privacy_notice"].setChecked(True)

    def test_default_block_and_distinct_choices(self):
        dlg = self.dlg
        self.assertFalse(dlg.owner_invite.isChecked())
        self.assertFalse(dlg.b_send.isEnabled())
        dlg.send()
        self.assertEqual(self.calls, [])
        self.reply = [(200,self.response)]
        dlg.load_policy()
        self.drain()
        self.assertEqual(dlg.policy_views["terms"].toPlainText(), self.response["registration_policy"]["terms"]["text"])
        self.assertFalse(dlg.policy_checks["terms"].isChecked())
        self.assertFalse(dlg.policy_checks["privacy_notice"].isChecked())
        dlg.policy_checks["terms"].setChecked(True)
        self.assertFalse(dlg.b_send.isEnabled())
        dlg.policy_checks["privacy_notice"].setChecked(True)
        self.assertTrue(dlg.b_send.isEnabled())

    def test_confirmation_reaffirmation_and_stale_challenge_preserved(self):
        dlg = self.dlg
        self.reply = [(200,self.response)]
        dlg.load_policy()
        self.drain()
        self.accept_both()
        self.reply = [(202,{"ok":True}), (200,self.response)]
        dlg.send()
        self.drain()
        self.assertEqual(dlg._requested_email, EMAIL)
        self.assertFalse(dlg.policy_checks["terms"].isChecked())
        self.assertFalse(dlg.policy_checks["privacy_notice"].isChecked())
        self.assertFalse(dlg.b_complete.isEnabled())
        self.accept_both()
        self.reply = [(200,policy_response("v3")), (200,policy_response("v3"))]
        dlg.token.setText(TOKEN)
        dlg.password.setText(PASSWORD)
        dlg.repeat.setText(PASSWORD)
        dlg.confirm()
        self.drain()
        self.assertEqual(dlg._requested_email, EMAIL)
        self.assertEqual(dlg.token.text(), "")
        self.assertEqual(dlg.password.text(), "")
        self.assertFalse(dlg.b_complete.isEnabled())
        self.assertFalse(any(path.endswith("/verify") for path,_ in self.calls))

    def test_owner_selection_is_explicit(self):
        dlg=self.dlg
        self.reply = [(503,{})]
        dlg.load_policy()
        self.drain()
        self.assertFalse(dlg.owner_invite.isChecked())
        self.assertFalse(dlg.b_send.isEnabled())
        dlg.owner_invite.setChecked(True)
        self.assertTrue(dlg.b_send.isEnabled())
        self.reply=[(202,{"ok":True})]
        dlg.send()
        self.drain()
        self.assertEqual(self.calls[-1],("/api/account/register",{"email":EMAIL}))
        dlg.owner_invite.setChecked(False)
        self.assertEqual(dlg._requested_email,"")
        self.assertFalse(dlg.b_send.isEnabled())

    def test_long_versions_do_not_expand_tabs_and_unavailable_docs_stay_compact(self):
        dlg = self.dlg
        self.assertTrue(dlg.policy_tabs.isHidden())
        self.reply = [(503,{})]
        dlg.load_policy()
        self.drain()
        self.assertTrue(dlg.policy_tabs.isHidden())
        self.assertFalse(dlg.b_send.isEnabled())
        version = "v" + "x"*63
        self.reply = [(200,policy_response(version))]
        dlg.load_policy()
        self.drain()
        self.assertFalse(dlg.policy_tabs.isHidden())
        self.assertEqual((dlg.policy_tabs.tabText(0),dlg.policy_tabs.tabText(1)),("Условия регистрации","Политика"))
        for index,key in enumerate(("terms","privacy_notice")):
            self.assertIn(version,dlg.policy_tabs.tabToolTip(index))
            self.assertIn(version,dlg.policy_views[key].accessibleDescription())
            self.assertFalse(dlg.policy_checks[key].isChecked())
        dlg.owner_invite.setChecked(True)
        self.assertTrue(dlg.policy_tabs.isHidden())
        self.assertEqual(dlg.policy_tabs.tabToolTip(0),"")
