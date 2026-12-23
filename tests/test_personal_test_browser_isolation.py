"""Offline regression: legacy browser transport is unavailable in personal TEST."""
import contextlib
import unittest
from unittest.mock import Mock, patch
from courtmon import cdp, ego, gas
from courtmon import personal_test_config as cfg, personal_test_scope as scope


class PersonalTestBrowserIsolation(unittest.TestCase):
    def assert_denied(self, calls):
        with patch.object(cfg, "PERSONAL_TEST_BUILD", True):
            for name, call in calls.items():
                with self.subTest(name=name), self.assertRaises(scope.PersonalTestScopeError):
                    call()

    def test_test_chrome_and_browser_state_denied_before_io(self):
        w = Mock()
        tab = Mock()
        calls = {
            "configured_engine": cdp.configured_engine,
            "engine": cdp.engine,
            "set_engine": lambda: cdp.set_engine("chrome"),
            "factory": lambda: cdp.Chrome("synthetic-profile", 9223),
            "constructor": lambda: cdp.ChromeWindow("synthetic-profile", 9223),
            "running": lambda: cdp.ChromeWindow.running(w),
            "launch": lambda: cdp.ChromeWindow.launch(w),
            "_launch": lambda: cdp.ChromeWindow._launch(w, "about:blank", 0),
            "minimize": lambda: cdp.ChromeWindow.minimize(w),
            "shutdown": lambda: cdp.ChromeWindow.shutdown(w),
            "background_close": lambda: cdp.ChromeWindow._close_background_target(w, tab, "id", "ws"),
            "background_tab": lambda: cdp.ChromeWindow.background_tab(w),
            "pages": lambda: cdp.ChromeWindow.pages(w),
            "tab": lambda: cdp.ChromeWindow.tab(w, "https://example.invalid"),
            "websocket": lambda: cdp.Tab("ws://127.0.0.1:9223"),
            "websocket_close": lambda: cdp.Tab.close(tab),
            "websocket_call": lambda: cdp.Tab.call(tab, "Browser.close"),
            "websocket_wait": lambda: cdp.Tab.wait_for(tab, lambda _: True),
            "state_dir": cdp.state_dir,
            "touch": lambda: cdp.touch("chrome-9223"),
            "last_activity": lambda: cdp.last_activity("chrome-9223"),
            "own_add": lambda: cdp.own_add("chrome-9223", "id"),
            "own_remove": lambda: cdp.own_remove("chrome-9223", "id"),
            "own_ids": lambda: cdp.own_ids("chrome-9223"),
            "hold": lambda: cdp.hold("chrome-9223", "synthetic").__enter__(),
            "holds": lambda: cdp.holds("chrome-9223"),
            "handoff": lambda: cdp.handoff(tab, "synthetic"),
            "handoffs": lambda: cdp.handoffs("chrome-9223"),
            "handed_off_target": lambda: cdp.handed_off_target("chrome-9223", "id"),
            "profile": lambda: cdp._verify_profile(9223, "synthetic-profile"),
            "idle_reason": lambda: cdp.idle_reason("chrome-9223"),
            "close_idle": cdp.close_idle,
            "_close_window_idle": lambda: cdp._close_window_idle(w, idle_s=0, busy=False, next_work_s=None, say=Mock()),
        }
        with patch.object(cdp, "Path", side_effect=AssertionError), patch.object(cdp, "requests") as net, \
             patch.object(cdp.subprocess, "Popen", side_effect=AssertionError):
            self.assert_denied(calls)
            self.assertEqual(net.mock_calls, [])
        self.assertEqual(w.mock_calls + tab.mock_calls, [])

    def test_test_ego_denied_before_state_or_bridge_access(self):
        bridge, tab = Mock(), Mock()
        calls = {
            "cli_path": ego.cli_path,
            "exe_path": ego.exe_path,
            "available": ego.available,
            "state_file": ego._state_file,
            "port": ego._free_port,
            "render": lambda: ego.render_bridge(9223, "synthetic"),
            "constructor": lambda: ego.Ego(state_file="synthetic", cli="synthetic"),
            "load": lambda: ego.Ego._load(bridge),
            "rpc": lambda: ego.Ego.rpc(bridge, "quit"),
            "running": lambda: ego.Ego.running(bridge),
            "launch": lambda: ego.Ego.launch(bridge),
            "shutdown": lambda: ego.Ego.shutdown(bridge),
            "close_tabs": lambda: ego.Ego.close_tabs(bridge),
            "pages": lambda: ego.Ego.pages(bridge),
            "tab": lambda: ego.Ego.tab(bridge, "https://example.invalid"),
            "background_tab": lambda: ego.Ego.background_tab(bridge),
            "close_idle": ego.close_idle,
            "_close_idle": lambda: ego._close_idle(bridge=bridge),
            "tab_constructor": lambda: ego.EgoTab(bridge, "id"),
            "tab_call": lambda: ego.EgoTab.call(tab, "Browser.close"),
            "tab_wait": lambda: ego.EgoTab.wait_for(tab, lambda _: True),
            "tab_drain": lambda: ego.EgoTab._drain(tab),
        }
        with patch.object(ego, "Path", side_effect=AssertionError), patch.object(ego, "requests") as net, \
             patch.object(ego.subprocess, "Popen", side_effect=AssertionError):
            self.assert_denied(calls)
            self.assertEqual(net.mock_calls, [])
        self.assertEqual(bridge.mock_calls + tab.mock_calls, [])

    def test_test_gas_denied_even_with_explicit_existing_tab(self):
        db, tab = Mock(), Mock()
        calls = {
            "profile_dir": gas.profile_dir,
            "files_dir": gas.files_dir,
            "port": lambda: gas.port_of(db),
            "chrome": lambda: gas.chrome(9223),
            "hold": lambda: gas._hold(tab, "synthetic"),
            "keep": lambda: gas.keep_browser_reason(db),
            "open_site": lambda: gas.open_site(db),
            "login_config": lambda: gas.login_config(db),
            "login_loop": lambda: gas.login_loop(tab, {}),
            "auto_login": lambda: gas.auto_login(9223, {}),
            "state": lambda: gas.state(db),
            "snapshot": lambda: gas.snapshot(tab, "synthetic"),
            "open_appeals": lambda: gas._open_appeals(tab),
            "set_period": lambda: gas._set_period(tab, "1", "2"),
            "api_call": lambda: gas._api_call(tab, "synthetic"),
            "collect": lambda: gas._collect(tab, 1, [], set()),
            "fetch": lambda: gas.fetch_appeals(db),
            "download": lambda: gas.download(db, "https://example.invalid", "synthetic"),
            "refresh": lambda: gas.refresh(db),
            "fill": lambda: gas.fill_letter(db, {}),
            "fill_direct": lambda: gas._fill_letter(tab, {}, None, None),
            "send": lambda: gas.send_letter(db),
            "attach": lambda: gas._attach(tab, []),
            "type": lambda: gas._type(tab, "#id", "synthetic"),
            "enter_code": lambda: gas._enter_code(tab, "0", 1),
            "click": lambda: gas._click(tab, "#id"),
        }
        with patch.object(gas, "app_dir", side_effect=AssertionError):
            self.assert_denied(calls)
        self.assertEqual(db.mock_calls + tab.mock_calls, [])

    def test_stable_cannot_attach_or_cleanup_reserved_test_namespace(self):
        self.assertIs(cfg.PERSONAL_TEST_BUILD, False)
        p = r"C:\Users\Synthetic\AppData\Local\CourtMonitor-personal-test\data\browser-profile"
        with self.assertRaises(cdp.CdpError):
            cdp.ChromeWindow(p, 9223)
        self.assertFalse(cdp._verify_profile(9223, p))
        win = Mock(profile=p)
        self.assertFalse(cdp._close_window_idle(win, idle_s=0, busy=False, next_work_s=None, say=Mock()))
        self.assertEqual(win.mock_calls, [])
        with self.assertRaises(cdp.CdpError):
            ego.Ego(space=scope.TEST_NAMESPACE)
        bridge = Mock(space=scope.TEST_NAMESPACE)
        self.assertFalse(ego._close_idle(bridge=bridge))
        self.assertEqual(bridge.mock_calls, [])
        with self.assertRaises(cdp.CdpError):
            ego.Ego(state_file=p)
        with self.assertRaises(cdp.CdpError):
            ego.render_bridge(9223, "synthetic", space=scope.TEST_NAMESPACE, keep_dir="synthetic")

    def test_stable_browser_constants_and_pure_functions_unchanged(self):
        with patch.object(cdp, "_engine", None), patch.object(cdp, "_cache", (0.0, None)):
            cdp.set_engine("chrome")
            self.assertEqual(cdp.engine(), "chrome")
        self.assertEqual(gas.port_of(), cdp.DEFAULT_PORT)
        self.assertEqual(ego.SPACE, "CourtMonitor")
        self.assertEqual(ego.ego_key(), "ego-CourtMonitor")
        self.assertEqual(cdp.chrome_key(9223), "chrome-9223")
        body = ego.render_bridge(9223, "synthetic", keep_dir="synthetic")
        self.assertIn('const SPACE = "CourtMonitor";', body)
        self.assertEqual(gas.region_for("г. Москва"), "Город Москва")

if __name__ == "__main__":
    unittest.main()
