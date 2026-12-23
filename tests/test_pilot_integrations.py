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


    def test_scheduled_tick_skips_telegram_summary_and_connector_retries(self):
        from datetime import datetime
        from courtmon import pilot_courts as PC, resources as R
        today=datetime.now().strftime("%Y-%m-%d")
        db=Mock()
        db.get_setting.side_effect=lambda key,default="": today if key=="last_backup_day" else default
        svc=Mock(db=db)
        svc._shutdown_started=svc._quit_preflight=svc._maintenance_paused=False
        svc._running_check=False
        svc._next_license_mono=svc._next_captcha_tick=float("inf")
        svc._next_feed=svc._next_load_log=svc._next_idle_close=svc._next_sync=datetime.max
        svc._next_update_check=datetime.min
        svc._deadlines_day=""
        svc._retry_ids=[]
        svc._bot_wanted=True
        svc._connecting=False
        svc._last_attempt=datetime.min
        svc.tg_api.side_effect=AssertionError("Telegram client constructed by timer")
        svc.start_bot.side_effect=AssertionError("Telegram retry started by timer")
        svc._claim.side_effect=AssertionError("Telegram summary slot claimed by timer")
        values={"check_times":"","summary_time":"08:00","summary_enabled":"1","auto_update":"1"}
        with patch.object(S.lic,"COMMERCIAL_BUILD",True),patch.object(S.lic,"is_blocked",return_value=False), \
             patch.object(PC,"enabled",return_value=True),patch.object(R,"economy",return_value=True), \
             patch.object(S,"msk_now",return_value=datetime(2099,12,23,12)), \
             patch.object(S,"setting",side_effect=lambda _db,k:values.get(k,"")):
            S.Service.tick(svc)
            S.Service.tick(svc)
        svc.tg_api.assert_not_called()
        svc.start_bot.assert_not_called()
        svc._claim.assert_not_called()
        svc.check_update_background.assert_not_called()
        svc._submit.assert_not_called()
        svc.refresh_deadlines.assert_called_once()
        self.assertNotIn("done_summary",[call.args[0] for call in db.set_setting.call_args_list])
        self.assertNotIn("rates_day",[call.args[0] for call in db.set_setting.call_args_list])


    def test_pilot_public_monitoring_has_no_selected_case_limit(self):
        svc=Mock(db=Mock())
        svc._captcha_split_ids.side_effect=lambda ids:(ids,[])
        svc._post_check_blocks.return_value=False
        svc._begin.return_value=object()
        svc._submit.return_value=True
        ids=[11,22,33,44]
        with patch.object(S.lic,"is_blocked",return_value=False), \
             patch.object(S,"setting",return_value="1"), \
             patch("courtmon.actionlog.record"):
            self.assertTrue(S.Service.run_check(svc,ids))
        svc._captcha_split_ids.assert_called_once_with(ids)
        svc._submit.assert_called_once()
        self.assertEqual(svc._submit.call_args.args[0],"check")
