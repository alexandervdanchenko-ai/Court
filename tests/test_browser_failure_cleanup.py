"""Browser failure cleanup uses only owned resources; no live court requests."""
import contextlib
from unittest.mock import MagicMock, patch

import pytest

from courtmon import bot, cdp, ego, service


def test_chrome_exact_target_cleanup_retries_and_retains_marker():
    w = cdp.ChromeWindow("/tmp/profile", port=9999)
    removed = []
    b = MagicMock()
    with patch.object(cdp, "own_remove", side_effect=lambda key, tid: removed.append(tid)):
        b.call.return_value = {"success": True}
        assert w._close_background_target(b, "x")
        assert removed == ["x"]
        b.call.side_effect = cdp.CdpError("broken")
        with patch.object(w, "pages", side_effect=[
            [{"id": "x"}, {"id": "other"}], [{"id": "other"}]
        ]), patch.object(cdp, "requests") as rq:
            assert w._close_background_target(b, "x")
            rq.get.assert_called_once_with("http://127.0.0.1:9999/json/close/x", timeout=5)
        assert removed == ["x", "x"]
        with patch.object(w, "pages", side_effect=cdp.CdpError("broken")):
            assert not w._close_background_target(b, "x")
        assert removed == ["x", "x"]


def test_chrome_target_connection_error_still_closes_created_target():
    w = cdp.ChromeWindow("/tmp/profile", port=9999)
    browser = MagicMock()
    browser.call.return_value = {"targetId": "x"}
    with patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
         patch.object(cdp, "requests") as rq, \
         patch.object(cdp, "Tab", side_effect=[browser, cdp.CdpError("tab open failed")]), \
         patch.object(cdp, "own_add"), patch.object(w, "_close_background_target") as close:
        rq.get.return_value.json.return_value = {"webSocketDebuggerUrl": "ws://fake"}
        with pytest.raises(cdp.CdpError, match="tab open failed"):
            with w.background_tab():
                pytest.fail("unexpected opened tab")
        close.assert_called_once_with(browser, "x")
        browser.close.assert_called_once()


def test_ego_failed_navigation_cleans_up_exact_label():
    e = ego.Ego.__new__(ego.Ego)
    e.space = "test"
    with patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
         patch.object(e, "rpc", create=True) as rpc, patch.object(ego, "EgoTab") as fake:
        rpc.side_effect = lambda op, **kw: {"label": "target"} if op == "open" else True
        fake.return_value.call.side_effect = cdp.CdpError("navigation failed")
        with pytest.raises(cdp.CdpError, match="navigation failed"):
            with e.background_tab("https://example.invalid"):
                pytest.fail("unexpected opened tab")
        assert [c.args for c in rpc.call_args_list] == [("open",), ("close",)]
        assert rpc.call_args_list[0].kwargs["url"] == "about:blank"
        assert rpc.call_args_list[1].kwargs["label"] == "target"


def test_ego_transient_close_failure_has_only_one_retry():
    e = ego.Ego.__new__(ego.Ego)
    e.space = "test"
    with patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
         patch.object(cdp, "handoffs", return_value=[]), \
         patch.object(e, "rpc", create=True, side_effect=[
             {"label": "target"}, cdp.CdpError("transient"), [{"label": "target"}], True
         ]) as rpc:
        with e.background_tab():
            pass
        assert [c.args[0] for c in rpc.call_args_list] == ["open", "close", "pages", "close"]
        assert all(c.kwargs["label"] == "target" for c in rpc.call_args_list if c.args[0] == "close")


def test_ego_user_control_does_not_retry():
    e = ego.Ego.__new__(ego.Ego)
    e.space = "test"
    with patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
         patch.object(e, "rpc", create=True, side_effect=[
             {"label": "target"}, cdp.CdpError("ego ждёт действий пользователя")
         ]) as rpc:
        with e.background_tab():
            pass
        assert [c.args[0] for c in rpc.call_args_list] == ["open", "close"]


def test_service_immediate_cleanup_uses_existing_idle_guard():
    s = MagicMock()
    with patch.object(cdp, "close_idle", return_value=True) as close, \
         patch.object(service, "Database") as database, patch.object(service, "db_path"):
        assert service.Service._close_browser_after_failed_check(s)
        close.assert_called_once_with(database.return_value, busy=s.browser_busy, idle_s=0, log=bot.log)


def test_service_cleanup_error_does_not_mask_check_result():
    s = MagicMock()
    with patch.object(cdp, "close_idle", side_effect=cdp.CdpError("transient")), \
         patch.object(service, "Database"), patch.object(service, "db_path"), patch.object(bot, "log"):
        assert not service.Service._close_browser_after_failed_check(s)


def test_active_telegram_check_protects_browser():
    s = MagicMock()
    s._portals_chain = False
    s._flags = {}
    s.bot.lock.locked.return_value = True
    assert "Telegram" in service.Service.browser_busy(s)


def test_monitor_aggregates_browser_failure_without_dropping_other_results():
    with patch.object(bot, "Database") as database, patch.object(bot, "db_path"), \
         patch.object(bot, "_check_group", return_value={
             "changes": [], "errors": ["timeout"], "need_card": [], "checked": 0, "waiting": [],
             "browser_errors": 1,
         }):
        database.return_value.case.return_value = {"url": "https://example.invalid", "id": 1}
        res = bot.run_checks([1])
        assert res["browser_errors"] == 1 and res["errors"] == ["timeout"]


def test_foreign_blank_tab_keeps_own_window_open():
    w = cdp.ChromeWindow("/tmp/profile", port=9999)
    pages = [{"id": "owned", "url": "about:blank", "webSocketDebuggerUrl": "ws://own"},
             {"id": "foreign", "url": "about:blank", "webSocketDebuggerUrl": "ws://foreign"}]
    with patch.object(w, "pages", side_effect=[pages, [pages[1]]]), patch.object(w, "shutdown") as shutdown, \
         patch.object(cdp, "idle_reason", return_value=""), patch.object(cdp, "own_ids", return_value={"owned"}), \
         patch.object(cdp, "handoffs", return_value=[]), \
         patch.object(cdp, "Tab") as tab, patch.object(cdp, "own_remove"), \
         patch.object(cdp, "_verify_profile", return_value=True), patch.object(cdp, "requests") as rq:
        tab.return_value.__enter__.return_value.eval.return_value = {"focus": False}
        assert cdp._close_window_idle(w, idle_s=0, busy=False, next_work_s=None, say=lambda _m: None)
        shutdown.assert_not_called()
        rq.get.assert_called_once_with("http://127.0.0.1:9999/json/close/owned", timeout=5)
