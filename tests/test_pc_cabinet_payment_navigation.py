"""Pure/AST guard and real signed-state tests; no native Qt, browser or transport."""
import ast
import base64
import hashlib
import json
import sqlite3
import types
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch, Mock

from courtmon import license as LIC
from courtmon.personal_cabinet import cabinet_snapshot, trusted_cabinet_url


class FixedOriginTests(unittest.TestCase):
    def test_only_fixed_origin(self):
        for origin in ("https://license.example.invalid", "https://LICENSE.example.invalid:443/"):
            self.assertEqual(trusted_cabinet_url(origin),"https://license.example.invalid/account")
        for bad in (None,"", "http://license.example.invalid", "https://license.example.invalid/account",
                    "https://license.example.invalid?", "https://license.example.invalid#",
                    "https://license.example.invalid?token=fixture", "https://license.example.invalid#paid",
                    "https://evil.invalid@license.example.invalid", "https://license.example.invalid:8443",
                    "https://license.example.invalid:", "https://license.example.invalid\\@evil.invalid",
                    "https://license.example.invalid\n", "https://license.example.invalid%2f",
                    "https://license.example.invalid.", "https://127.0.0.1", "https://0x7f.0.0.0x1",
                    "https://[::1]", "https://lіcense.example.invalid", "file:///account", "//license.example.invalid"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                trusted_cabinet_url(bad)


def methods():
    # Compile exact methods from the real ActivationForm; no import/initialization
    # of Qt in this portable test. The native Qt test remains separate.
    source=Path(__file__).resolve().parents[1]/"courtmon/ui_license.py"
    tree=ast.parse(source.read_text(encoding="utf-8"))
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="ActivationForm")
    names={"open_cabinet","_application_state_changed","_start_payment_check","_payment_done"}
    selected=[n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name in names]
    assert {n.name for n in selected}==names
    opened=[];browser=types.SimpleNamespace(openUrl=Mock(side_effect=lambda url:opened.append(url) or True))
    namespace={"__package__":"courtmon","LIC":LIC,"QUrl":lambda value:value,
               "QDesktopServices":browser,"Qt":types.SimpleNamespace(ApplicationActive="active")}
    exec(compile(ast.Module(body=selected,type_ignores=[]),str(source),"exec"),namespace)
    form=types.SimpleNamespace(db=object(),_cabinet_check_armed=False,_payment_busy=False,
                               result=Mock(),b_refresh=Mock(),b_cabinet=Mock(),
                               on_unlocked=Mock(),on_payment_checked=Mock(),_schedule_hard_lock=Mock())
    for name in names:setattr(form,name,types.MethodType(namespace[name],form))
    return form,browser,opened


class ASTNavigationTests(unittest.TestCase):
    def test_invalid_failed_duplicate_return_and_personal_guard(self):
        f,browser,opened=methods()
        f._start_payment_check=Mock()
        with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"server_url",return_value="http://bad.invalid"):
            f.open_cabinet();browser.openUrl.assert_not_called();self.assertFalse(f._cabinet_check_armed)
        with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"server_url",return_value="https://license.example.invalid"):
            browser.openUrl.side_effect=RuntimeError("fixture failure")
            f.open_cabinet();self.assertFalse(f._cabinet_check_armed)
            self.assertIn("новый платёж не создан",f.result.setText.call_args.args[0])
            browser.openUrl.reset_mock(side_effect=True);browser.openUrl.return_value=True
            f.open_cabinet();f.open_cabinet()
            browser.openUrl.assert_called_once_with("https://license.example.invalid/account")
            self.assertTrue(f._cabinet_check_armed);f._start_payment_check.assert_not_called()
            self.assertIn("прежний заказ",f.result.setText.call_args.args[0])
            f._application_state_changed("inactive");f._start_payment_check.assert_not_called()
            f._application_state_changed("active");f._application_state_changed("active")
            f._start_payment_check.assert_called_once_with();self.assertFalse(f._cabinet_check_armed)
            f._payment_busy=True;f.open_cabinet();browser.openUrl.assert_called_once()
        browser.openUrl.reset_mock()
        with patch.object(LIC,"COMMERCIAL_BUILD",False):f.open_cabinet();browser.openUrl.assert_not_called()

    def test_single_worker_cancel_pending_and_confirmed_gate(self):
        import courtmon
        import sys
        f,_,_=methods();f.db=types.SimpleNamespace(path=":memory:")
        temporary=types.SimpleNamespace(conn=Mock())
        workers=[]
        f._payment_result=types.SimpleNamespace(emit=f._payment_done)
        database=types.ModuleType("courtmon.db");database.Database=Mock(return_value=temporary)
        jobs=types.SimpleNamespace(start=lambda work,**kwargs:workers.append(work))
        with patch.dict(sys.modules,{"courtmon.db":database}),patch.object(courtmon,"ui_jobs",jobs,create=True), \
             patch.object(LIC,"desktop_payment_check",return_value=(False,"Платёж отменён.")) as check, \
             patch.object(LIC,"is_blocked",return_value=True) as blocked:
            f._start_payment_check();f._start_payment_check();self.assertEqual(len(workers),1)
            self.assertTrue(f._payment_busy);f.b_cabinet.setEnabled.assert_called_with(False)
            workers[0]();check.assert_called_once_with(temporary)
            temporary.conn.close.assert_called_once();f.on_unlocked.assert_not_called()
            self.assertIn("отменён",f.result.setText.call_args.args[0]);f.b_cabinet.setEnabled.assert_called_with(True)
            check.return_value=(False,"Платёж ещё не подтверждён.")
            f._start_payment_check();workers[1]();f.on_unlocked.assert_not_called()
            check.return_value=(True,"Платёж подтверждён сервером.")
            f._start_payment_check();workers[2]();f.on_unlocked.assert_not_called()  # signed local state still blocked
            blocked.return_value=False
            f._start_payment_check();workers[3]();f.on_unlocked.assert_called_once_with()


class SignedAuthorityTests(unittest.TestCase):
    def test_actual_license_refuses_return_or_wrong_signature_session(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        db=types.SimpleNamespace(conn=sqlite3.connect(":memory:"))
        db.conn.row_factory=sqlite3.Row;self.addCleanup(db.conn.close)
        db.conn.executescript("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);"
                              "CREATE TABLE license_state(id INT PRIMARY KEY,install_id,firm,tariff,paid_until,status,blob,last_ok,updated_at);")
        def setting(key,default=""):
            row=db.conn.execute("SELECT value FROM settings WHERE key=?",(key,)).fetchone()
            return row[0] if row else default
        def put(key,value):
            db.conn.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,value));db.conn.commit()
        db.get_setting=setting;db.set_setting=put
        with patch.object(LIC, "COMMERCIAL_BUILD", True), patch.object(LIC, "_secure_account_token", return_value=""), \
             patch.object(LIC.uuid, "uuid4") as generate, patch.object(LIC, "_account_post") as network:
            snapshot = cabinet_snapshot(db)
            self.assertTrue(snapshot.blocked)
            self.assertEqual((snapshot.phase, snapshot.phase_ttl_ms), ("Уточнить в веб-кабинете", 0))
            self.assertEqual(db.conn.total_changes, 0)
            generate.assert_not_called()
            network.assert_not_called()
        put(LIC.SETTING_ACCOUNT_EMAIL,"fixture@example.invalid");put("install_id","a"*32)
        put(LIC.SETTING_ACCOUNT_STATUS,"subscription_inactive")
        private=Ed25519PrivateKey.generate();public=private.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
        tokens=["a"*43];now=LIC._utcnow();fmt=lambda d:d.strftime("%Y-%m-%d %H:%M:%S")
        payload={"account_kind":"personal","format":"courtmon-license/1","install_id":"a"*32,
                 "session_tag":hashlib.sha256(tokens[0].encode()).hexdigest(),"status":"active",
                 "issued_at":fmt(now-timedelta(minutes=1)),"lease_until":fmt(now+timedelta(days=1)),
                 "paid_until":fmt(now+timedelta(days=30)),"tariff":{},"lock_mode":"hard"}
        signed=lambda body:{"payload":body,"sig":base64.b64encode(private.sign(LIC.canonical(body))).decode()}
        with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"SERVER_PUBLIC_KEY_PEM",public), \
             patch.object(LIC,"_secure_account_token",side_effect=lambda _:tokens[0]),patch.object(LIC,"_account_post") as post:
            for state in ("pending","canceled","unknown","credited"):
                post.return_value=(200,{"state":"subscription_inactive","payment_state":state})
                self.assertFalse(LIC.desktop_payment_check(db)[0]);self.assertTrue(cabinet_snapshot(db).blocked)
            self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM license_state").fetchone()[0],0)
            warning = ("Сервер сообщил о зачислении, но подписанное разрешение не принято. "
                       "Не оплачивайте повторно. Проверьте существующий заказ или обратитесь в поддержку.")
            for case, permit in (("missing", None), ("bad signature", {**signed(payload), "sig":"AAAA"}),
                                 ("wrong session", signed({**payload, "session_tag":"wrong"}))):
                with self.subTest(permit=case):
                    put(LIC.SETTING_ACCOUNT_STATUS,"subscription_inactive")
                    response = {"state":"active", "payment_state":"credited"}
                    if permit is not None:
                        response["license"] = permit
                    post.return_value = (200, response)
                    ok, message = LIC.desktop_payment_check(db)
                    self.assertFalse(ok)
                    self.assertTrue(cabinet_snapshot(db).blocked)
                    self.assertEqual(setting(LIC.SETTING_ACCOUNT_STATUS), "signed_out")
                    self.assertEqual(db.conn.execute("SELECT COUNT(*) FROM license_state").fetchone()[0], 0)
                    self.assertEqual(message, warning)
            for status, payment in ((200,"pending"), (200,"unknown"), (403,"credited"), (429,"credited")):
                put(LIC.SETTING_ACCOUNT_STATUS,"subscription_inactive")
                post.return_value = (status, {"state":"active","payment_state":payment})
                ok, message = LIC.desktop_payment_check(db)
                self.assertFalse(ok)
                self.assertNotIn("зачислении", message)
            for key, changed in ((LIC.SETTING_ACCOUNT_EMAIL, "other@example.invalid"),
                                 ("install_id", "b"*32), (LIC.SETTING_PROFILE_OWNER, "other"),
                                 (LIC.SETTING_ACCOUNT_STATUS, "signed_out"),
                                 (LIC.SETTING_ACCOUNT_STATUS, "logout_pending"),
                                 (LIC.SETTING_ACCOUNT_STATUS, "replaced")):
                put(LIC.SETTING_ACCOUNT_STATUS,"subscription_inactive")
                original = setting(key)
                def switch(*args, **kwargs):
                    put(key, changed)
                    return 200, {"state":"active","payment_state":"credited"}
                post.side_effect = switch
                ok, message = LIC.desktop_payment_check(db)
                self.assertFalse(ok)
                self.assertNotIn("зачислении", message)
                put(key, original)
            put(LIC.SETTING_ACCOUNT_STATUS,"subscription_inactive")
            def stale(*_a,**_k):
                tokens[0]="b"*43
                return 200,{"state":"active","payment_state":"credited","license":signed(payload)}
            post.side_effect=stale
            ok, message = LIC.desktop_payment_check(db)
            self.assertFalse(ok)
            self.assertTrue(cabinet_snapshot(db).blocked)
            self.assertNotIn("зачислении", message)
            self.assertNotIn("платеж", message.lower())
            tokens[0]="a"*43;post.side_effect=None
            post.return_value=(200,{"state":"active","payment_state":"credited","license":signed(payload)})
            self.assertTrue(LIC.desktop_payment_check(db)[0])
            from courtmon import desktop_entitlement_display as display
            changes = db.conn.total_changes
            with patch.object(display, "current", wraps=display.current) as current:
                self.assertFalse(cabinet_snapshot(db).blocked)
                self.assertEqual(current.call_args.args[:2], (tokens[0], "a"*32))
            self.assertEqual(db.conn.total_changes, changes)
            self.assertTrue(all(call.args[1]=="/api/account/desktop/payment-check" for call in post.call_args_list))
            self.assertTrue(all(call.args[2]=={"install_id":"a"*32} for call in post.call_args_list))

            post.reset_mock()
            for stored, bound in ((None, "a"*32), ("", ""), ("   ", "   ")):
                with self.subTest(stored=stored):
                    db.conn.execute("DELETE FROM settings WHERE key='install_id'")
                    if stored is not None:
                        put("install_id", stored)
                    body = dict(payload, install_id=bound)
                    blob = json.dumps(signed(body))
                    self.assertEqual(LIC.verify_blob(blob), body)
                    db.conn.execute("UPDATE license_state SET blob=? WHERE id=1", (blob,))
                    db.conn.commit()
                    changes = db.conn.total_changes
                    with patch.object(LIC.uuid, "uuid4", wraps=LIC.uuid.uuid4) as generate:
                        snapshot = cabinet_snapshot(db)
                        self.assertEqual(LIC._evaluate(db), (True, "invalid_signature", None))
                    self.assertTrue(snapshot.blocked)
                    self.assertFalse(snapshot.paid or snapshot.lease)
                    self.assertEqual((snapshot.phase, snapshot.phase_ttl_ms), ("Уточнить в веб-кабинете", 0))
                    post.assert_not_called()
                    self.assertEqual(db.conn.total_changes, changes)
                    generate.assert_not_called()


if __name__=="__main__":unittest.main()
