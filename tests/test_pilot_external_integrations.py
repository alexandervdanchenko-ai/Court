"""Local pilot external integrations denied before network, file or OS access."""
import sqlite3
import unittest
from unittest.mock import patch, Mock

from courtmon import (ai, ai_policy, build_config, consultant, consultant_tools,
                      kplus_local, kplus_online, pilot_integrations as PI, webchat)
from courtmon.db import Database


class PilotExternalTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(build_config, "LOCAL_PILOT_BUILD", True))
        self.db = Mock()
        self.db.get_setting.side_effect = AssertionError("configuration should not be read")

    def denied(self, fn, *args):
        with self.assertRaises(RuntimeError if fn in (consultant_tools.t_search, consultant_tools.t_open,
                              consultant_tools.t_article, consultant_tools.t_contents, consultant_tools.t_launch,
                              consultant_tools.t_methods, consultant_tools.t_call, consultant_tools.load_last,
                              consultant_tools.save_last, ai_policy.approve, ai_policy.require)
                               else Exception) as ex:
            fn(*args)
        self.assertIn("Локальный пилот", str(ex.exception))

    def test_ai_no_grant_session_or_browser(self):
        cfg = {"provider": "anthropic", "key": "synthetic-only"}
        with patch.object(ai.requests, "Session", side_effect=AssertionError("network session")):
            for fn, args in [(ai.chat, (cfg, [])), (ai.test, (cfg,)), (ai._session, (cfg,)),
                             (ai._post, (cfg, "/v1/messages")), (ai._web, (cfg, "synthetic")),
                             (ai.Conversation, (cfg, "synthetic", [])),
                             (ai_policy.approve, (self.db, cfg, "test")),
                             (ai_policy.require, (cfg,)), (webchat.open_window, (None,)),
                             (webchat.ask, (None, "synthetic"))]:
                self.denied(fn, *args)
        self.assertEqual(ai.settings(self.db)["key"], "")
        self.db.get_setting.assert_not_called()

    def test_consultant_no_grpc_process_or_browser(self):
        cfg = consultant.Settings(login="synthetic", password="synthetic")
        for fn, args in [(consultant.call, (cfg, "test")), (consultant._channel, ("synthetic",)),
                         (consultant.check, (cfg,)), (consultant.methods, (cfg,)),
                         (consultant.search_any, (self.db, "synthetic")), (consultant.install_protos, ([],)),
                         (kplus_local._W, ()), (kplus_local.KPlus, (self.db,)),
                         (kplus_local.start_cons, (None,)), (kplus_local.launcher_choose, ()),
                         (kplus_online.Online, ())]:
            self.denied(fn,*args)
        self.assertFalse(consultant.settings(self.db).configured)
        self.assertIsNone(kplus_local.find_dir(self.db))
        self.assertTrue(kplus_local.status(self.db)["simulated"])
        self.assertTrue(kplus_online.status()["simulated"])
        self.db.get_setting.assert_not_called()

    def test_consultant_tools_no_cache_or_egress(self):
        for fn in (consultant_tools.t_search, consultant_tools.t_open, consultant_tools.t_article,
                   consultant_tools.t_contents, consultant_tools.t_launch, consultant_tools.t_methods,
                   consultant_tools.t_call):
            self.denied(fn,self.db,{})
        self.denied(consultant_tools.save_last,"api","synthetic","all",[])
        self.denied(consultant_tools.load_last)
        self.assertTrue(consultant_tools.t_status(self.db,{})["simulated"])
        self.db.get_setting.assert_not_called()

    def test_credentials_hidden_rejected_clearable_monitor_settings_unchanged(self):
        # Exercise the actual Database get/set methods against a tiny isolated
        # in-memory synthetic table, without instantiating the production DB.
        db = object.__new__(Database)
        db.conn = sqlite3.connect(":memory:")
        self.addCleanup(db.conn.close)
        db.conn.execute("CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT)")
        blocked = ("ai_key_custom", "ai_base_custom", "ai_proxy", "cons_login",
                   "cons_password", "cons_host", "cons_proto_dir", "kplus_dir")
        for key in blocked:
            db.conn.execute("INSERT INTO settings VALUES(?,?)",(key,"synthetic-existing"))
            db.conn.commit()
            self.assertEqual(db.get_setting(key,"hidden"),"hidden")
            with self.assertRaisesRegex(ValueError,"Локальный пилот"):
                db.set_setting(key,"synthetic-new")
            self.assertEqual(db.conn.execute("SELECT value FROM settings WHERE key=?",(key,)).fetchone()[0],
                             "synthetic-existing")
            db.set_setting(key,"")
            self.assertIsNone(db.conn.execute("SELECT value FROM settings WHERE key=?",(key,)).fetchone())
        db.set_setting("check_times","09:00")
        self.assertEqual(db.get_setting("check_times"),"09:00")
        with patch.object(build_config,"LOCAL_PILOT_BUILD",False):
            db.set_setting("cons_login","synthetic-stable")
            self.assertEqual(db.get_setting("cons_login"),"synthetic-stable")
            self.assertFalse(PI.active())
