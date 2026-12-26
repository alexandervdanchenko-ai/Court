"""Synthetic native registration: pinned origin, no browser/DB/session changes."""
import os
import sys
import types
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from courtmon import account_registration as ACC
from courtmon import license as LIC

BASE="https://license.example.invalid"
TOKEN="T"*43
EMAIL="lawyer@example.invalid"
PASSWORD="synthetic test password"


class ChallengeClientTests(unittest.TestCase):
    def setUp(self):
        patches=(patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"DEFAULT_SERVER",BASE))
        for p in patches:
            p.start(); self.addCleanup(p.stop)

    def test_exact_token_or_pinned_link_and_action(self):
        self.assertEqual(ACC.parse_confirmation(TOKEN,"register"),TOKEN)
        self.assertEqual(ACC.parse_confirmation(BASE+"/account/verify#token="+TOKEN,"register"),TOKEN)
        self.assertEqual(ACC.parse_confirmation(BASE+"/account/reset#token="+TOKEN,"reset"),TOKEN)
        for link in (BASE+"/account/reset#token="+TOKEN,
                     BASE+"/account/verify?token="+TOKEN,
                     BASE+"/account/verify?#token="+TOKEN,
                     BASE+"/account/verify#token="+TOKEN+"&x=1",
                     "http://license.example.invalid/account/verify#token="+TOKEN,
                     "https://license.example.invalid.evil.invalid/account/verify#token="+TOKEN,
                     "https://license.example.invalid@evil.invalid/account/verify#token="+TOKEN,
                     "https://evil.invalid@license.example.invalid/account/verify#token="+TOKEN,
                     "https://license.example.invalid:444/account/verify#token="+TOKEN,
                     "https://license.example.invalid\\@evil.invalid/account/verify#token="+TOKEN,
                     "https://license.example.invalid/account/verify/#token="+TOKEN,
                     TOKEN+"A","123456"):
            with self.subTest(link=link):
                self.assertEqual(ACC.parse_confirmation(link,"register"),"")

    def test_invalid_build_origin_or_legacy_no_requests(self):
        for origin in ("",None,"http://host.invalid","https://host.invalid:8443",
                       "https://host.invalid/path","https://host.invalid?","https://a@host.invalid"):
            with self.subTest(origin=origin),patch.object(LIC,"DEFAULT_SERVER",origin),patch.object(LIC,"_account_post") as call:
                self.assertFalse(ACC.request_challenge(EMAIL,"owner_register")[0])
                self.assertFalse(ACC.complete_challenge(TOKEN,PASSWORD,"owner_register")[0])
                call.assert_not_called()
        with patch.object(LIC,"COMMERCIAL_BUILD",False),patch.object(LIC,"_account_post") as call:
            self.assertFalse(ACC.request_challenge(EMAIL,"owner_register")[0])
            self.assertFalse(ACC.complete_challenge(TOKEN,PASSWORD,"owner_register")[0])
            call.assert_not_called()

    def test_exact_request_bodies_and_explicit_confirmation(self):
        with patch.object(LIC,"_account_post",return_value=(202,{"ok":True,"message":"DO NOT SHOW"})) as call:
            ok,msg=ACC.request_challenge("LAWYER@EXAMPLE.INVALID","owner_register")
            self.assertTrue(ok);self.assertNotIn("DO NOT SHOW",msg)
            call.assert_called_once_with(None,"/api/account/register",{"email":EMAIL})
        for purpose,path in (("owner_register","/api/account/verify"),("reset","/api/account/reset/complete")):
            with self.subTest(purpose=purpose),patch.object(LIC,"_account_post",return_value=(200,{"ok":True,"token":"DO NOT SHOW"})) as call:
                ok,msg=ACC.complete_challenge(TOKEN,PASSWORD,purpose)
                self.assertTrue(ok);self.assertNotIn("DO NOT SHOW",msg);self.assertIn("Войдите",msg)
                call.assert_called_once_with(None,path,{"token":TOKEN,"password":PASSWORD})
        with patch.object(LIC,"_account_post",return_value=(202,{"ok":True})) as call:
            self.assertTrue(ACC.request_challenge(EMAIL,"reset")[0])
            call.assert_called_once_with(None,"/api/account/reset",{"email":EMAIL})

    def test_validations_password_and_purpose(self):
        for password in ("x"*11,"x"*129,"😀"*65,"x"*11+"\x00","x"*11+"\ud800"):
            # Avoid a surrogate in failure formatting/output.
            self.assertFalse(ACC.password_valid(password))
        self.assertTrue(ACC.password_valid("я"*128))
        self.assertTrue(ACC.password_valid("x"*12))
        with patch.object(LIC,"_account_post") as call:
            self.assertFalse(ACC.request_challenge("bad", "owner_register")[0])
            self.assertFalse(ACC.request_challenge(EMAIL, ["bad"])[0])
            self.assertFalse(ACC.complete_challenge("123456",PASSWORD,"owner_register")[0])
            self.assertFalse(ACC.complete_challenge(TOKEN,"short","owner_register")[0])
            call.assert_not_called()

    def test_generic_status_never_echoes_credentials_or_server_body(self):
        for status in (200,400,429,503,500):
            with self.subTest(status=status),patch.object(LIC,"_account_post",return_value=(status,{"error":TOKEN+PASSWORD})):
                ok,msg=ACC.complete_challenge(TOKEN,PASSWORD,"owner_register")
                self.assertFalse(ok);self.assertNotIn(TOKEN,msg);self.assertNotIn(PASSWORD,msg)
        with patch.object(LIC,"_account_post",return_value=(202,{"ok":False})):
            self.assertFalse(ACC.request_challenge(EMAIL,"owner_register")[0])
        with patch.object(LIC,"_account_post",side_effect=RuntimeError(TOKEN+PASSWORD)):
            self.assertNotIn(TOKEN,ACC.complete_challenge(TOKEN,PASSWORD,"owner_register")[1])

    def test_real_transport_uses_fixed_https_no_redirect_no_proxy(self):
        calls=[]
        class Response:
            status_code=202
            def json(self):return {"ok":True}
        class Session:
            trust_env=True
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def post(self,url,**kwargs):
                calls.append((url,kwargs,self.trust_env));return Response()
        fake=types.SimpleNamespace(Session=Session)
        with patch.dict(sys.modules,{"requests":fake}):
            self.assertTrue(ACC.request_challenge(EMAIL,"owner_register")[0])
            self.assertEqual(len(calls),1)
            url,kwargs,trust_env=calls[0]
            self.assertEqual(url,BASE+"/api/account/register")
            self.assertFalse(trust_env)
            self.assertIs(kwargs["allow_redirects"],False)
            self.assertEqual(kwargs["json"],{"email":EMAIL})
            self.assertNotIn("Authorization",kwargs["headers"])
            Response.status_code=302
            self.assertFalse(ACC.request_challenge(EMAIL,"owner_register")[0])
            self.assertEqual(len(calls),2)


class NativeChallengeUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            raise unittest.SkipTest("Native Qt unavailable")
        cls.app=QApplication.instance() or QApplication([])

    def setUp(self):
        for p in (patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"DEFAULT_SERVER",BASE)):
            p.start();self.addCleanup(p.stop)
        self.db=types.SimpleNamespace(get_setting=lambda key,default="":default)

    def test_dialog_sends_then_confirm_with_no_auto_login(self):
        from PySide6.QtWidgets import QLineEdit,QDialog
        from courtmon.ui_account_registration import EmailChallengeDialog
        from courtmon import ui_jobs
        dlg=EmailChallengeDialog(self.db,"register",EMAIL)
        self.addCleanup(dlg.close)
        self.assertFalse(dlg.b_complete.isEnabled())
        self.assertFalse(dlg.b_send.isEnabled())  # ordinary registration default-deny
        dlg.owner_invite.setChecked(True)
        self.assertEqual(dlg.token.echoMode(),QLineEdit.Password)
        self.assertEqual(dlg.password.echoMode(),QLineEdit.Password)
        def run(fn,**kwargs):fn()
        with patch.object(ui_jobs,"start",side_effect=run),patch.object(ACC,"request_challenge",return_value=(True,"generic")) as send,patch.object(ACC,"complete_challenge",return_value=(True,"Войдите")) as complete,patch.object(LIC,"desktop_login") as login:
            dlg.send();self.app.processEvents()
            send.assert_called_once_with(EMAIL,"owner_register")
            self.assertTrue(dlg.b_complete.isEnabled())
            self.assertFalse(dlg.b_send.isEnabled())
            dlg.token.setText(BASE+"/account/verify#token="+TOKEN)
            dlg.password.setText(PASSWORD);dlg.repeat.setText(PASSWORD)
            dlg.confirm();self.app.processEvents()
            complete.assert_called_once_with(TOKEN,PASSWORD,"owner_register")
            login.assert_not_called()
            self.assertEqual(dlg.result(),QDialog.DialogCode.Accepted)
            self.assertEqual(dlg.token.text(),"");self.assertEqual(dlg.password.text(),"");self.assertEqual(dlg.repeat.text(),"")

    def test_activation_form_native_registration_button(self):
        from PySide6.QtWidgets import QDialog
        from courtmon.ui_license import ActivationForm
        from courtmon import ui_account_registration,secretstore
        fake=types.SimpleNamespace(exec=lambda:QDialog.DialogCode.Accepted,
             email=types.SimpleNamespace(text=lambda:EMAIL),success_message="Войдите",deleteLater=lambda:None)
        with patch.object(LIC,"_secure_account_token",return_value=""),patch.object(secretstore,"available",return_value=True),patch.object(ui_account_registration,"EmailChallengeDialog",return_value=fake) as dialog,patch.object(LIC,"desktop_login") as login:
            form=ActivationForm(self.db)
            self.addCleanup(form.close)
            form.key.setText(PASSWORD)
            form.b_register.click()
            dialog.assert_called_once()
            self.assertEqual(form.email.text(),EMAIL)
            self.assertEqual(form.key.text(),"")
            login.assert_not_called()


if __name__=="__main__":
    unittest.main()
