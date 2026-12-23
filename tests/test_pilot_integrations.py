"""Pilot connector isolation: fail closed before credentials, network and OS."""
import unittest
from unittest.mock import Mock, patch
from courtmon import build_config
from courtmon import calendar_sync as CAL, tg_api as TG, personal_mobile as P
from courtmon import claude_desktop as CD, mcp_policy as MP, service as S


class PilotConnectorTests(unittest.TestCase):
    def setUp(self):
        flag=patch.object(build_config,"LOCAL_PILOT_BUILD",True,create=True)
        flag.start(); self.addCleanup(flag.stop)
        self.db=Mock()
        self.db.get_setting.side_effect=AssertionError("connector setting read")
        self.db.set_setting.side_effect=AssertionError("connector setting written")
        self.db.conn.execute.side_effect=AssertionError("database read")

    def test_calendar_no_credentials_or_session_even_for_forced_action(self):
        self.assertFalse(CAL.enabled(self.db))
        self.assertFalse(CAL.feed_enabled(self.db))
        self.assertEqual(CAL.feed_url(self.db),"")
        with self.assertRaises(CAL.CalDavError):
            CAL.sync(self.db,client=Mock())
        with self.assertRaises(CAL.FeedError):
            CAL.publish_feed(self.db,session=Mock(),force=True)
        with self.assertRaises(CAL.FeedError):
            CAL.rotate_feed(self.db,session=Mock())
        self.db.get_setting.assert_not_called()
        self.db.set_setting.assert_not_called()

    def test_telegram_and_mobile_never_construct_transport(self):
        with self.assertRaises(TG.TgError) as err:
            TG.TgApi("synthetic-token")
        self.assertEqual(err.exception.code,"local_pilot")
        self.assertFalse(P.enabled(self.db))
        for fn in (lambda:P.pair(self.db,consent=True),lambda:P.publish(self.db),lambda:P.disconnect(self.db)):
            with self.assertRaises(P.MobileError):
                fn()
        self.db.conn.execute.assert_not_called()

    def test_mcp_no_external_file_or_credentials(self):
        paths=Mock(side_effect=AssertionError("external config accessed"))
        with patch.object(CD,"config_paths",paths):
            with self.assertRaises(RuntimeError):CD.install()
            with self.assertRaises(RuntimeError):CD.uninstall()
            self.assertEqual(CD.retarget(),[])
            self.assertEqual(CD.remove_pointing_to("anything"),[])
            self.assertEqual(CD.check(repair=True)["status"],"pilot")
            self.assertIn("Имитация",CD.status())
        paths.assert_not_called()
        self.assertEqual(MP.current(self.db),("off",False))
        self.assertFalse(MP.allowed(self.db,"get_case",{}))
        with self.assertRaises(ValueError):MP.set_policy(self.db,"documents",True)

    def test_service_no_scheduler_or_registry_for_integrations(self):
        svc=Mock(db=self.db)
        self.assertEqual(S.Service.token(svc),"")
        self.assertFalse(S.Service.start_bot(svc))
        ok,notice=S.Service.test_connection(svc,"synthetic")
        self.assertFalse(ok);self.assertIn("данные не отправлены",notice)
        self.assertIsNone(S.Service.sync_calendar(svc,self.db))
        with self.assertRaises(RuntimeError):S.Service.sync_calendar(svc,self.db,raise_errors=True)
        self.assertFalse(S.Service.personal_mobile_action(svc,"pair","test",True))
        self.assertFalse(S.autostart_enabled())
        self.assertIsNone(S.set_autostart(True))
        svc._submit.assert_not_called()
        self.db.get_setting.assert_not_called()
