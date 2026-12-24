"""Portal browser lifecycle: isolated read tabs and explicitly handed-off manual login."""
import contextlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from courtmon import cdp, gas, kad, mosgorsud as MG, moslk


def _background(ch):
    t = MagicMock()
    closed = []
    @contextlib.contextmanager
    def open_tab(*a, **k):
        try:
            yield t
        finally:
            closed.append(True)
    ch.background_tab = open_tab
    return t, closed


def test_gas_state_does_not_create_new_tabs_on_redirect():
    ch = MagicMock(kind="chrome")
    ch.pages.return_value = [{"url": gas.ESIA + "/login"},
                             {"url": "https://ej.sudrf.ru.example.invalid/"}]
    with patch.object(gas, "chrome", return_value=ch), patch.object(cdp, "Tab") as t:
        for _ in range(3):
            assert not gas.state()["loggedIn"]
        t.assert_not_called()
        ch.tab.assert_not_called()


def test_gas_state_attaches_to_existing_chrome_without_marking_activity():
    ch = MagicMock(kind="chrome")
    ch.pages.return_value = [{"url": gas.APPEALS_URL, "webSocketDebuggerUrl": "ws://test"}]
    with patch.object(gas, "chrome", return_value=ch), patch.object(cdp, "Tab") as t:
        t.return_value.__enter__.return_value.eval.return_value = {"loggedIn": True, "user": "Пользователь"}
        assert gas.state()["user"] == "Пользователь"
        t.assert_called_once_with("ws://test", timeout=10, activity=False)
        ch.tab.assert_not_called()


def test_gas_state_ego_inspects_existing_page_only():
    ch = MagicMock(kind="ego")
    ch.rpc.side_effect = [[{"label": "keep", "url": gas.APPEALS_URL}],
                          {"result": {"value": {"loggedIn": True, "user": "Пользователь"}}}]
    with patch.object(gas, "chrome", return_value=ch):
        assert gas.state()["loggedIn"]
    assert [c.args for c in ch.rpc.call_args_list] == [("pages",), ("cdp",)]
    assert all(c.kwargs["_activity"] is False for c in ch.rpc.call_args_list)
    ch.tab.assert_not_called()


def test_login_gives_up_after_three_lost_connections():
    tab = MagicMock()
    tab.eval.side_effect = cdp.CdpError("lost connection")
    with patch.object(gas.time, "sleep"):
        ok, msg = gas.login_loop(tab, {"password": "test"}, timeout=300)
    assert not ok and "трёх попыток" in msg
    assert tab.eval.call_count == 3
    tab.call.assert_not_called()


def test_otp_handoff_preserves_visible_authentication_tab():
    tab = MagicMock()
    tab.eval.return_value = {"stage": "otp", "origin": gas.ESIA, "n": 6}
    with patch.object(cdp, "handoff") as handoff:
        ok, msg = gas.login_loop(tab, {"password": "test"}, stop_at_otp=True)
    assert not ok and "одноразовый код" in msg
    handoff.assert_called_once_with(tab, "вход через Госуслуги ждёт одноразового кода")
    tab.call.assert_called_once_with("Page.bringToFront")


def test_gas_history_on_parser_error_closes_own_background_only():
    ch = MagicMock()
    tab, closed = _background(ch)
    with patch.object(gas, "chrome", return_value=ch), \
         patch.object(gas, "_open_appeals", side_effect=cdp.CdpError("broken page")):
        with pytest.raises(cdp.CdpError):
            gas.fetch_appeals()
    assert closed == [True]
    ch.tab.assert_not_called()


def test_gas_history_uses_separate_login_at_most_once():
    ch = MagicMock(port=12345)
    tab, closed = _background(ch)
    cfg = {"method": "password", "password": "test"}
    with patch.object(gas, "chrome", return_value=ch), \
         patch.object(gas, "_manual_pending", return_value=False), \
         patch.object(gas, "_open_appeals", side_effect=["требуется вход", None, "требуется вход"]), \
         patch.object(gas, "auto_login", side_effect=lambda *a, **k: (closed == [True], "ok")) as login, \
         patch.object(gas, "_api_call", return_value=0):
        out, reason = gas.fetch_appeals(cfg=cfg)
    assert not out and reason == "требуется вход"
    login.assert_called_once_with(12345, cfg, None, timeout=120, stop_at_otp=True)
    assert closed == [True, True, True]
    ch.tab.assert_not_called()


def test_gas_history_does_not_overwrite_pending_manual_login():
    ch = MagicMock()
    tab, closed = _background(ch)
    cfg = {"method": "password", "password": "test"}
    with patch.object(gas, "chrome", return_value=ch), \
         patch.object(gas, "_manual_pending", return_value=True), \
         patch.object(gas, "_open_appeals", return_value="требуется вход"), \
         patch.object(gas, "auto_login") as login, patch.object(gas, "snapshot") as snapshot:
        out, reason = gas.fetch_appeals(cfg=cfg)
    assert out == [] and reason == "требуется вход" and closed == [True]
    login.assert_not_called()
    snapshot.assert_not_called()
    ch.tab.assert_not_called()


def test_gas_download_does_not_fetch_from_wrong_origin():
    ch = MagicMock()
    tab, closed = _background(ch)
    tab.wait.return_value = False
    with patch.object(gas, "chrome", return_value=ch):
        assert gas.download(None, "https://ej.sudrf.ru/api/appealsHistory/getFile?fileId=2", Path("unused.pdf")) is None
    tab.eval.assert_not_called()
    assert closed == [True]
    ch.tab.assert_not_called()


def test_kad_manual_challenge_has_handoff_before_queue_interrupt():
    ch = MagicMock()
    tab, closed = _background(ch)
    tab.wait.return_value = False
    tab.eval.side_effect = ["challenge", True]
    visible = MagicMock()
    ch.tab.return_value.__enter__.return_value = visible
    events = []
    from courtmon import kad_captcha
    def manual(reason):
        events.append("manual")
        raise RuntimeError("wait for human")
    with patch.object(cdp, "Chrome", return_value=ch), \
         patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
         patch.object(cdp, "handoff", side_effect=lambda *a: events.append("handoff")), \
         patch.object(kad_captcha, "classify_html", return_value=kad_captcha.CAPTCHA), \
         patch.object(gas, "profile_dir", return_value="unused"):
        with pytest.raises(RuntimeError, match="wait for human"):
            kad._browser_html(12345, "https://kad.arbitr.ru/Card/test", on_manual=manual)
    assert events == ["handoff", "manual"]
    assert closed == [True]


def test_mos_manual_challenge_preserved_after_wait():
    url = MG.SEARCH
    ch = MagicMock()
    tab, closed = _background(ch)
    tab.wait.return_value = False
    tab.eval.side_effect = [url, "challenge", True]
    visible = MagicMock()
    visible.wait.return_value = False
    visible.eval.side_effect = [url, "challenge", True]
    ch.tab.return_value.__enter__.return_value = visible
    with patch.object(cdp, "Chrome", return_value=ch), \
         patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
         patch.object(cdp, "handoff") as handoff, patch.object(MG, "_snapshot_html"), \
         patch.object(gas, "profile_dir", return_value="unused"):
        with pytest.raises(MG.SudrfError):
            MG._browser_html(12345, url)
    assert closed == [True]
    handoff.assert_called_once_with(visible, "ручная проверка браузера Мосгорсуда")


def test_mos_lk_never_overwrites_pending_manual_login():
    ch = MagicMock()
    tab, closed = _background(ch)
    with patch.object(cdp, "Chrome", return_value=ch), patch.object(gas, "profile_dir", return_value="unused"), \
         patch.object(gas, "_manual_pending", return_value=True), patch.object(MG, "lk_logged_in", return_value=False):
        items, error = moslk.fetch(12345, cfg={"method": "password", "password": "test"})
    assert items == {} and "требуется вход" in error and closed == [True]
    ch.tab.assert_not_called()

def test_mos_lk_login_runs_only_after_temporary_tab_closed():
    ch = MagicMock()
    tab, closed = _background(ch)
    cfg = {"method": "password", "password": "test"}
    with patch.object(cdp, "Chrome", return_value=ch), \
         patch.object(gas, "profile_dir", return_value="unused"), \
         patch.object(gas, "_manual_pending", return_value=False), \
         patch.object(gas, "_hold", return_value=contextlib.nullcontext()), \
         patch.object(MG, "lk_logged_in", return_value=False), \
         patch.object(moslk, "login", side_effect=lambda *a, **k: (closed == [True], "ok")) as login:
        items, error = moslk.fetch(12345, cfg=cfg)
    assert items == {} and "требуется вход" in error
    assert closed == [True, True]
    login.assert_called_once()

def test_open_esia_tab_blocks_automatic_login_even_without_marker():
    ch = MagicMock(key="test")
    ch.pages.return_value = [{"url": gas.ESIA + "/login"}]
    with patch.object(cdp, "handoffs", return_value=[]):
        assert gas._manual_pending(ch)


def test_mos_captcha_over_stale_card_is_not_accepted():
    url = MG.BASE + "/services/cases/civil/details/test"
    ch = MagicMock()
    tab, closed = _background(ch)
    tab.wait.return_value = True
    tab.eval.side_effect = [url, "<div class='card-sud'>stale card</div>", True]
    visible = MagicMock()
    visible.wait.return_value = False
    visible.eval.side_effect = [url, "challenge", True]
    ch.tab.return_value.__enter__.return_value = visible
    with patch.object(cdp, "Chrome", return_value=ch), \
         patch.object(cdp, "hold", return_value=contextlib.nullcontext()), \
         patch.object(cdp, "handoff") as handoff, patch.object(MG, "_snapshot_html"), \
         patch.object(gas, "profile_dir", return_value="unused"):
        with pytest.raises(MG.SudrfError):
            MG._browser_html(12345, url)
    assert closed == [True]
    handoff.assert_called_once_with(visible, "ручная проверка браузера Мосгорсуда")

@pytest.mark.parametrize("origin", [None, "https://other.invalid"])
def test_unconfirmed_otp_is_not_handed_off(origin):
    tab = MagicMock()
    tab.eval.return_value = {"stage": "otp", "origin": origin, "n": 6}
    with patch.object(cdp, "handoff") as handoff:
        ok, msg = gas.login_loop(tab, {"password": "test"}, stop_at_otp=True)
    assert not ok and "вручную" in msg
    handoff.assert_not_called()
    tab.call.assert_not_called()


def test_mos_unexpected_location_refused_before_reading_card():
    ch = MagicMock()
    tab, closed = _background(ch)
    tab.eval.return_value = "https://other.invalid/"
    with patch.object(cdp, "Chrome", return_value=ch), patch.object(gas, "profile_dir", return_value="unused"):
        with pytest.raises(MG.SudrfError, match="Адрес ответа"):
            MG._browser_html(12345, MG.SEARCH)
    assert closed == [True]
    tab.eval.assert_called_once_with("location.href", timeout=10)
    ch.tab.assert_not_called()
