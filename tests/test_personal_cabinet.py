"""Native cabinet view: synthetic verified states and local-only navigation."""
import os
import types
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM","offscreen")
from courtmon import license as LIC
from courtmon.personal_cabinet import summary_text

EMAIL="lawyer@example.invalid"
PAYLOAD={"account_kind":"personal","format":"courtmon-license/1",
         "paid_until":"2099-12-31 13:15:00","lease_until":"2099-12-29 08:00:00",
         "session_tag":"PRIVATE_SYNTHETIC_TAG","trial_until":"2099-01-01",
         "tariff":{"blocks":[],"seats":1,"period_days":30}}


class CabinetSummaryTests(unittest.TestCase):
    def setUp(self):
        p=patch.object(LIC,"COMMERCIAL_BUILD",True);p.start();self.addCleanup(p.stop)
        self.db=Mock()
        self.db.get_setting.side_effect=lambda key,default="": EMAIL if key==LIC.SETTING_ACCOUNT_EMAIL else default

    def summary(self, blocked, reason, payload):
        with patch.object(LIC,"_evaluate",return_value=(blocked,reason,payload)) as evaluate,patch.object(LIC,"_account_post") as network:
            result=summary_text(self.db)
            evaluate.assert_called_once_with(self.db)
            network.assert_not_called()
            self.db.set_setting.assert_not_called()
            return result

    def test_active_verified_lease_and_base_tariff_not_trial_claim(self):
        s=self.summary(False,"",PAYLOAD)
        self.assertIn(EMAIL,s);self.assertIn("Доступ активен по подписанному разрешению",s)
        self.assertIn("31.12.2099 13:15 UTC",s);self.assertIn("29.12.2099 08:00 UTC",s)
        self.assertIn("Базовый тариф: 30 дней, количество дел не ограничено. Актуальная цена — в личном кабинете.",s)
        self.assertIn("количество дел не ограничено",s)
        self.assertNotIn("PRIVATE_SYNTHETIC_TAG",s)
        self.assertNotIn("01.01.2099",s);self.assertIn("7 дней бесплатно после регистрации",s)
        self.assertIn("30 дней вместо остатка пробного",s)
        self.assertIn("только в веб-кабинете",s)

    def test_subscription_expired_vs_offline_lease_vs_inactive(self):
        expired=self.summary(True,"expired",PAYLOAD)
        lease=self.summary(True,"lease_expired",PAYLOAD)
        inactive=self.summary(True,"subscription_inactive",None)
        self.assertIn("Срок доступа истёк по последнему подписанному разрешению.",expired)
        self.assertIn("Истёк срок офлайн-разрешения",lease)
        self.assertNotIn("Срок доступа истёк по последнему подписанному разрешению.",lease)
        self.assertIn("31.12.2099",lease)
        self.assertIn("Сервер не подтвердил активный доступ.",inactive)
        self.assertIn("Нет подтверждённых данных",inactive)
        self.assertNotIn("31.12.2099",inactive)

    def test_no_stale_date_from_invalid_revoked_or_missing_lease(self):
        for reason in ("not_activated","signed_out","replaced","logout_pending",
                       "waiting_for_previous","invalid_signature","other_install"):
            with self.subTest(reason=reason):
                s=self.summary(True,reason,PAYLOAD)
                self.assertIn("Нет подтверждённых данных",s)
                self.assertNotIn("31.12.2099",s)
                self.assertNotIn("Доступ активен",s)
        for payload in (None,{"account_kind":"wrong"}, {**PAYLOAD,"lease_until":None}):
            s=self.summary(False,"",payload)
            self.assertNotIn("Доступ активен",s)

    def test_unknown_data_and_legacy_fallback(self):
        with patch.object(LIC,"_evaluate",side_effect=RuntimeError("private diagnostic")):
            s=summary_text(self.db)
        self.assertNotIn("private diagnostic",s)
        self.assertNotIn("Доступ активен",s)
        with patch.object(LIC,"COMMERCIAL_BUILD",False),patch.object(LIC,"status_text",return_value="legacy") as old,patch.object(LIC,"_evaluate") as evaluate:
            self.assertEqual(summary_text(self.db),"legacy")
            old.assert_called_once_with(self.db);evaluate.assert_not_called()


class NativeNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from PySide6.QtWidgets import QApplication
        except ImportError:
            raise unittest.SkipTest("Native Qt unavailable")
        cls.app=QApplication.instance() or QApplication([])

    def test_panel_and_existing_settings_navigation(self):
        from courtmon.ui_settings import SettingsTab
        from courtmon.ui_license import LicensePanel
        db=types.SimpleNamespace(get_setting=lambda key,default="":EMAIL if key==LIC.SETTING_ACCOUNT_EMAIL else default)
        with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"DEFAULT_SERVER","https://license.example.invalid"),patch.object(LIC,"_evaluate",return_value=(False,"",PAYLOAD)),patch.object(LIC,"_account_post") as network:
            panel=LicensePanel(db);self.addCleanup(panel.close)
            self.assertIn("31.12.2099",panel.status.text())
            self.assertIn("Базовый тариф",panel.status.text())
            self.assertFalse(panel.mode.isEnabled())
            settings=types.SimpleNamespace(subtabs=Mock(),_page_widgets={"license":object()},license_panel=panel)
            SettingsTab.open_personal_cabinet(settings)
            settings.subtabs.setCurrentWidget.assert_called_once_with(settings._page_widgets["license"])
            network.assert_not_called()

    def test_main_shortcut_reuses_panel_and_respects_lock(self):
        from courtmon.ui_main import MainWindow
        target=object()
        window=types.SimpleNamespace(db=object(),tabs=Mock(),_lazy_tabs={"settings":target},
                                     settings_tab=Mock(),enforce_license_lock=Mock())
        with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"ui_allowed",return_value=False):
            MainWindow.open_personal_cabinet(window)
            window.enforce_license_lock.assert_called_once()
            window.tabs.setCurrentWidget.assert_not_called()
            window.settings_tab.open_personal_cabinet.assert_not_called()
        with patch.object(LIC,"COMMERCIAL_BUILD",True),patch.object(LIC,"ui_allowed",return_value=True):
            MainWindow.open_personal_cabinet(window)
            window.tabs.setCurrentWidget.assert_called_once_with(target)
            window.settings_tab.open_personal_cabinet.assert_called_once()


if __name__=="__main__":
    unittest.main()
