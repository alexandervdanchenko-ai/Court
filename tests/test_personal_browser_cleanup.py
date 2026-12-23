"""Synthetic cleanup regression tests; never contact a browser or court."""
import contextlib
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from courtmon import cdp, ego, gas, mosgorsud as MG


class BrowserCleanupTests(unittest.TestCase):
    def setUp(self):
        self.w = cdp.ChromeWindow("/tmp/synthetic-profile", port=9876)
        self.ws = "ws://127.0.0.1:9876/devtools/browser/synthetic"
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        p = patch.object(cdp, "state_dir", return_value=Path(self.temp.name))
        p.start()
        self.addCleanup(p.stop)

    def test_false_close_retains_marker(self):
        b = MagicMock()
        b.call.return_value = {"success": False}
        with patch.object(cdp, "own_remove") as removed, patch.object(cdp, "_verify_profile", return_value=True), \
             patch.object(cdp, "requests", new=MagicMock()) as rq, patch.object(self.w, "pages", return_value=[{"id": "owned"}, {"id": "other"}]):
            rq.get.return_value.json.return_value = {"webSocketDebuggerUrl": self.ws}
            self.assertFalse(self.w._close_background_target(b, "owned", self.ws))
            removed.assert_not_called()
            b.call.assert_called_once_with("Target.closeTarget", targetId="owned", timeout=10)
            self.assertEqual(["http://127.0.0.1:9876/json/version", "http://127.0.0.1:9876/json/close/owned"],
                             [call.args[0] for call in rq.get.call_args_list])
            self.assertTrue(all(call.kwargs["allow_redirects"] is False for call in rq.get.call_args_list))

    def test_fallback_requires_same_endpoint_and_profile(self):
        b = MagicMock()
        b.call.side_effect = cdp.CdpError("broken")
        with patch.object(cdp, "own_remove") as removed, patch.object(cdp, "_verify_profile", return_value=True), \
             patch.object(cdp, "requests", new=MagicMock()) as rq, patch.object(self.w, "pages", side_effect=[
                 [{"id": "owned"}, {"id": "other"}], [{"id": "other"}]
             ]):
            rq.get.return_value.json.return_value = {"webSocketDebuggerUrl": self.ws}
            self.assertTrue(self.w._close_background_target(b, "owned", self.ws))
            removed.assert_called_once_with(self.w.key, "owned")
        for changed, verified in [("ws://other", True), (self.ws, False), (self.ws, None)]:
            with patch.object(cdp, "own_remove") as removed, patch.object(cdp, "_verify_profile", return_value=verified), \
                 patch.object(cdp, "requests", new=MagicMock()) as rq, patch.object(self.w, "pages") as pages:
                rq.get.return_value.json.return_value = {"webSocketDebuggerUrl": changed}
                self.assertFalse(self.w._close_background_target(b, "owned", self.ws))
                self.assertEqual(1, rq.get.call_count)
                removed.assert_not_called()
                pages.assert_not_called()

    def test_constructor_failure_closes_created_target_under_hold(self):
        b = MagicMock()
        b.call.return_value = {"targetId": "owned"}
        with patch.object(cdp, "hold", return_value=contextlib.nullcontext()) as hold, \
             patch.object(cdp, "requests", new=MagicMock()) as rq, patch.object(cdp, "Tab", side_effect=[b, cdp.CdpError("tab open failed")]), \
             patch.object(cdp, "own_add") as add, patch.object(self.w, "_close_background_target") as close:
            rq.get.return_value.json.return_value = {"webSocketDebuggerUrl": self.ws}
            with self.assertRaisesRegex(cdp.CdpError, "tab open failed"):
                with self.w.background_tab():
                    self.fail("unexpected opened tab")
            close.assert_called_once_with(b, "owned", self.ws)
            add.assert_called_once_with(self.w.key, "owned")
            b.close.assert_called_once()
            hold.assert_called_once_with(self.w.key, "фоновая вкладка проверки")

    def test_handoff_preserves_exact_target(self):
        (Path(self.temp.name) / f"handoff-{self.w.key}-owned").write_text("{}", encoding="utf-8")
        b = MagicMock()
        with patch.object(cdp, "requests", new=MagicMock()) as rq, patch.object(cdp, "own_remove") as removed:
            self.assertFalse(self.w._close_background_target(b, "owned", self.ws))
            b.call.assert_not_called()
            rq.get.assert_not_called()
            removed.assert_not_called()

    def test_actual_listener_pid_not_an_unrelated_command_line(self):
        def conn(pid, host="127.0.0.1"):
            return types.SimpleNamespace(status="LISTEN", laddr=(host, self.w.port), pid=pid)
        fake = types.SimpleNamespace(CONN_LISTEN="LISTEN", net_connections=MagicMock(), Process=MagicMock())
        valid = ["chrome", f"--remote-debugging-port={self.w.port}", f"--user-data-dir={self.w.profile}"]
        with patch.dict(sys.modules, {"psutil": fake}):
            fake.net_connections.return_value = [conn(12)]
            fake.Process.return_value.cmdline.return_value = valid
            self.assertTrue(cdp._verify_profile(self.w.port, self.w.profile))
            fake.Process.assert_called_once_with(12)
            fake.Process.return_value.cmdline.return_value = ["other-browser", f"--remote-debugging-port={self.w.port}",
                                                             "--user-data-dir=/tmp/foreign"]
            self.assertFalse(cdp._verify_profile(self.w.port, self.w.profile))
            fake.Process.return_value.cmdline.return_value = valid + ["--remote-debugging-port=1"]
            self.assertFalse(cdp._verify_profile(self.w.port, self.w.profile))
            fake.Process.reset_mock()
            for rows in [[conn(None)], [], [conn(12), conn(13)], [conn(12, "0.0.0.0")]]:
                fake.net_connections.return_value = rows
                self.assertIsNot(cdp._verify_profile(self.w.port, self.w.profile), True)
            fake.Process.assert_not_called()
            fake.net_connections.side_effect = PermissionError("restricted")
            self.assertIsNone(cdp._verify_profile(self.w.port, self.w.profile))

    def test_unknown_or_foreign_port_never_inspects_or_closes(self):
        for proof in (None, False):
            with patch.object(cdp, "idle_reason", return_value=""), patch.object(cdp, "_verify_profile", return_value=proof), \
                 patch.object(self.w, "pages") as pages, patch.object(self.w, "shutdown") as shutdown, \
                 patch.object(cdp, "requests", new=MagicMock()) as rq:
                self.assertFalse(cdp._close_window_idle(self.w, idle_s=0, busy=False, next_work_s=None, say=lambda _m: None))
                pages.assert_not_called()
                shutdown.assert_not_called()
                rq.get.assert_not_called()

    def test_foreign_blank_page_kept_false_idle_close_not_counted(self):
        owned = {"id": "owned", "url": "about:blank", "webSocketDebuggerUrl": "ws://own"}
        foreign = {"id": "foreign", "url": "about:blank", "webSocketDebuggerUrl": "ws://foreign"}
        for final, success in [([foreign], True), ([owned, foreign], False)]:
            with patch.object(self.w, "pages", side_effect=[[owned, foreign], final]), patch.object(self.w, "shutdown") as shutdown, \
                 patch.object(cdp, "idle_reason", return_value=""), patch.object(cdp, "own_ids", return_value={"owned"}), \
                 patch.object(cdp, "handoffs", return_value=[]), patch.object(cdp, "Tab") as tab, \
                 patch.object(cdp, "own_remove") as removed, patch.object(cdp, "_verify_profile", return_value=True), \
                 patch.object(cdp, "requests", new=MagicMock()) as rq:
                tab.return_value.__enter__.return_value.eval.return_value = {"focus": False}
                self.assertEqual(success, cdp._close_window_idle(self.w, idle_s=0, busy=False, next_work_s=None, say=lambda _m: None))
                shutdown.assert_not_called()
                rq.get.assert_called_once_with("http://127.0.0.1:9876/json/close/owned", timeout=5, allow_redirects=False)
                self.assertEqual(int(success), removed.call_count)

    def test_whole_window_pins_browser_endpoint_and_confirms_close(self):
        owned = {"id": "owned", "url": "about:blank", "webSocketDebuggerUrl": "ws://own"}
        foreign = {"id": "foreign", "url": "about:blank", "webSocketDebuggerUrl": "ws://foreign"}
        for final, closed, success in [([owned], True, True), ([owned], False, False), ([owned, foreign], True, False)]:
            with patch.object(self.w, "pages", side_effect=[[owned], final]), patch.object(self.w, "shutdown", return_value=True) as shutdown, \
                 patch.object(self.w, "running", return_value=not closed), patch.object(cdp.time, "sleep"), \
                 patch.object(cdp, "idle_reason", return_value=""), patch.object(cdp, "own_ids", return_value={"owned"}), \
                 patch.object(cdp, "handoffs", return_value=[]), patch.object(cdp, "Tab") as tab, \
                 patch.object(cdp, "own_remove") as removed, patch.object(cdp, "_verify_profile", return_value=True), \
                 patch.object(cdp, "requests", new=MagicMock()) as rq:
                tab.return_value.__enter__.return_value.eval.return_value = {"focus": False}
                rq.get.return_value.json.return_value = {"webSocketDebuggerUrl": self.ws}
                self.assertEqual(success, cdp._close_window_idle(self.w, idle_s=0, busy=False, next_work_s=None, say=lambda _m: None))
                if foreign in final:
                    shutdown.assert_not_called()
                else:
                    shutdown.assert_called_once_with(expected_ws=self.ws)
                self.assertEqual(int(success), removed.call_count)
                rq.get.assert_called_once_with(self.w.base + "/json/version", timeout=5, allow_redirects=False)

    def test_shutdown_refuses_replaced_browser_endpoint(self):
        with patch.object(self.w, "running", return_value=True), patch.object(cdp, "requests", new=MagicMock()) as rq, \
             patch.object(cdp, "Tab") as tab:
            rq.get.return_value.json.return_value = {"webSocketDebuggerUrl": "ws://other-browser"}
            self.assertFalse(self.w.shutdown(expected_ws=self.ws))
            tab.assert_not_called()

    def test_ego_failed_navigation_exact_label_only(self):
        e = ego.Ego.__new__(ego.Ego)
        e.space = "synthetic"
        with patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
             patch.object(e, "rpc", create=True) as rpc, patch.object(ego, "EgoTab") as fake:
            rpc.side_effect = lambda op, **kw: {"label": "target"} if op == "open" else True
            fake.return_value.call.side_effect = cdp.CdpError("navigation failed")
            with self.assertRaisesRegex(cdp.CdpError, "navigation failed"):
                with e.background_tab("https://example.invalid"):
                    self.fail("unexpected open")
            self.assertEqual(["open", "close"], [c.args[0] for c in rpc.call_args_list])
            self.assertEqual("about:blank", rpc.call_args_list[0].kwargs["url"])
            self.assertEqual("target", rpc.call_args_list[1].kwargs["label"])

    def test_ego_close_bounded_manual_control_preserved(self):
        e = ego.Ego.__new__(ego.Ego)
        e.space = "synthetic"
        scenarios = [
            ([{"label": "target"}, cdp.CdpError("transient"), [{"label": "target"}], True],
             ["open", "close", "pages", "close"]),
            ([{"label": "target"}, cdp.CdpError("ego ждёт действий пользователя")], ["open", "close"]),
        ]
        for answers, calls in scenarios:
            with patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
                 patch.object(cdp, "handoffs", return_value=[]), patch.object(e, "rpc", create=True, side_effect=answers) as rpc:
                with e.background_tab():
                    pass
                self.assertEqual(calls, [c.args[0] for c in rpc.call_args_list])
                self.assertTrue(all(c.kwargs["label"] == "target" for c in rpc.call_args_list if c.args[0] == "close"))

    def test_mos_stale_card_does_not_override_captcha(self):
        ch, tab, visible = MagicMock(), MagicMock(), MagicMock()
        tab.wait.return_value = True
        tab.eval.side_effect = ["<div class='card-sud'>stale</div>", True]
        closed = []
        @contextlib.contextmanager
        def background(*a, **k):
            try:
                yield tab
            finally:
                closed.append(True)
        ch.background_tab = background
        visible.wait.return_value = False
        visible.eval.side_effect = ["challenge", True]
        ch.tab.return_value.__enter__.return_value = visible
        with patch.object(cdp, "Chrome", return_value=ch), patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
             patch.object(cdp, "handoff") as handoff, patch.object(MG, "_snapshot_html"), \
             patch.object(MG, "_good", return_value=True), patch.object(gas, "profile_dir", return_value="unused"):
            with self.assertRaises(MG.SudrfError):
                MG._browser_html(9876, MG.BASE + "/services/cases/civil/details/test")
        self.assertEqual([True], closed)
        handoff.assert_called_once_with(visible, "ручная проверка браузера Мосгорсуда")
        self.assertIn("!", visible.wait.call_args.args[0])

    def test_mos_manual_clear_returns_only_fresh_valid_card(self):
        ch, tab, visible = MagicMock(), MagicMock(), MagicMock()
        ch.background_tab.return_value.__enter__.return_value = tab
        tab.wait.return_value = True
        tab.eval.side_effect = ["stale", True]
        ch.tab.return_value.__enter__.return_value = visible
        visible.wait.return_value = True
        visible.eval.side_effect = ["fresh", False]
        with patch.object(cdp, "Chrome", return_value=ch), patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
             patch.object(cdp, "handoff") as handoff, patch.object(MG, "_good", return_value=True), \
             patch.object(gas, "profile_dir", return_value="unused"):
            self.assertEqual("fresh", MG._browser_html(9876, MG.BASE + "/services/cases/civil/details/test"))
        handoff.assert_not_called()

    def test_mos_download_never_fetch_from_wrong_origin(self):
        ch, tab, session = MagicMock(), MagicMock(), MagicMock()
        session.s.get.side_effect = RuntimeError("offline synthetic")
        ch.background_tab.return_value.__enter__.return_value = tab
        tab.wait.return_value = False
        monitor = types.SimpleNamespace(safe_name=lambda name: name)
        with patch.dict(sys.modules, {"courtmon.monitor": monitor}), patch.object(cdp, "Chrome", return_value=ch), \
             patch.object(gas, "profile_dir", return_value="unused"):
            with self.assertRaisesRegex(MG.SudrfError, "Не открылась страница"):
                MG.download_doc(session, MG.BASE + "/services/cases/docs/content/test", Path(self.temp.name), "synthetic", port=9876)
        tab.eval.assert_not_called()
        self.assertIn("location.origin", tab.wait.call_args.args[0])
        self.assertFalse(list(Path(self.temp.name).glob("*.pdf")))

    @unittest.skipUnless(shutil.which("node"), "Node unavailable")
    def test_ego_bridge_unknown_state_and_close_refusal_fail_closed(self):
        js = ego.BRIDGE_JS
        keep = js[js.index("async function keepOpen()"):js.index("while (!quitting)")]
        handle = js[js.index("async function handle(q)"):js.index("const srv =")]
        script = """
import assert from 'node:assert/strict';
const STATE_JS = 'synthetic';
let reject = true;
const marked = async () => false;
const p = {label:'owned', url: async()=> 'https://example.invalid',
  cdp: async()=>{throw new Error('unavailable')},
  close: async()=>{throw new Error('user control')}};
const task = {pages: async()=>{if(reject)throw new Error('unknown state');return [p]},
  page: ()=>p};
const page = ()=>p;
let quitting = false;
""" + keep + handle + """
assert.equal(await keepOpen(), true);
reject = false;
assert.equal(await keepOpen(), true);
await assert.rejects(handle({op:'close',label:'owned'}));
await assert.rejects(handle({op:'finish'}));
assert.equal(quitting,false);
"""
        subprocess.run(["node", "--input-type=module", "-e", script], check=True, timeout=10,
                       capture_output=True, text=True)


if __name__ == "__main__":
    unittest.main()
