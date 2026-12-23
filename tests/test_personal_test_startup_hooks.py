"""Offline regression: TEST must never use legacy external startup hooks."""
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch
from courtmon import claude_desktop as cd, mcp_server as mcp, service
from courtmon import personal_test_config as cfg, personal_test_scope as scope


class PersonalTestStartupHooksTests(unittest.TestCase):
    def test_service_and_run_gate_precede_initialization(self):
        def forbidden(*args, **kwargs):
            raise AssertionError("Unexpected external access")
        poison = Mock()
        poison.get_setting.side_effect = forbidden
        registry = MagicMock()
        registry.OpenKey.side_effect = forbidden
        calls = {
            "Service": lambda: service.Service(poison),
            "web_apply": lambda: service.Service.web_apply(None),
            "web_stop": lambda: service.Service.web_stop(None),
            "_submit": lambda: service.Service._submit(None, "sync", forbidden),
            "tick": lambda: service.Service.tick(None),
            "start_bot": lambda: service.Service.start_bot(None),
            "stop_bot": lambda: service.Service.stop_bot(None),
            "test_connection": lambda: service.Service.test_connection(None, "synthetic"),
            "new_pair_code": lambda: service.Service.new_pair_code(None),
            "new_invite": lambda: service.Service.new_invite(None),
            "sync_now": lambda: service.Service.sync_now(None),
            "tg_api": lambda: service.Service.tg_api(None),
            "token": lambda: service.Service.token(None),
            "Run enable": lambda: service.set_autostart(True),
            "Run disable": lambda: service.set_autostart(False),
        }
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True), \
             patch.object(service, "QTimer", side_effect=forbidden), \
             patch.object(service, "TaskPool", side_effect=forbidden), \
             patch.object(service.sys, "platform", "win32"), \
             patch.dict(sys.modules, {"winreg": registry}):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()
            self.assertFalse(service.autostart_enabled())
        poison.get_setting.assert_not_called()
        registry.OpenKey.assert_not_called()

    def test_claude_hooks_deny_even_explicit_paths_and_entries(self):
        poison = Mock()
        paths = [poison]
        calls = {
            "config_paths": lambda: cd.config_paths(),
            "server_entry": lambda: cd.server_entry(),
            "entries": lambda: cd.entries({"command": "synthetic", "args": ["--mcp"]}),
            "_load": lambda: cd._load(poison),
            "install": lambda: cd.install(paths, {"command": "synthetic", "args": ["--mcp"]}),
            "retarget": lambda: cd.retarget(paths),
            "remove_pointing_to": lambda: cd.remove_pointing_to("synthetic", paths),
            "uninstall": lambda: cd.uninstall(paths),
            "status": lambda: cd.status(paths),
            "check": lambda: cd.check(repair=True),
        }
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True), patch.object(cd, "Path", side_effect=AssertionError):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()
        self.assertEqual(poison.mock_calls, [])

    def test_direct_mcp_entrypoints_deny_before_db_or_streams(self):
        db = Mock(side_effect=AssertionError)
        fin, fout = Mock(), Mock()
        msg = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "list_cases"}}
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True), \
             patch.object(mcp, "_streams", side_effect=AssertionError), \
             patch.object(mcp, "_log", side_effect=AssertionError):
            for name, call in {
                "db": mcp._db,
                "handle": lambda: mcp.handle(msg, db_factory=db),
                "serve": lambda: mcp.serve(fin, fout, db_factory=db),
                "main": mcp.main,
            }.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()
        db.assert_not_called()
        self.assertEqual(fin.mock_calls + fout.mock_calls, [])

    def test_stable_personal_default_has_no_new_auth_requirement(self):
        self.assertIs(cfg.PERSONAL_TEST_BUILD, False)
        db = Mock(side_effect=AssertionError)
        self.assertEqual(mcp.handle({"id": 1, "method": "ping"}, db_factory=db)["result"], {})
        db.assert_not_called()
        entry = {"command": "CourtMonitor.exe", "args": ["--mcp"]}
        result = cd.entries(entry)
        self.assertEqual(result[cd.KEY], entry)
        self.assertEqual(result[cd.CONSULTANT_KEY]["args"], ["--mcp-consultant"])
        self.assertEqual(result[cd.FLASH_KEY]["args"], ["--mcp-flash"])
        registry = MagicMock()
        with patch.object(service.sys, "platform", "win32"), \
             patch.dict(sys.modules, {"winreg": registry}):
            self.assertTrue(service.autostart_enabled())
            service.set_autostart(False)
        delete = registry.DeleteValue
        delete.assert_called_once()
        self.assertEqual(delete.call_args.args[1], "CourtMonitor")

if __name__ == "__main__":
    unittest.main()
