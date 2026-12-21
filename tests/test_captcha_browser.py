"""Интеграция CaptchaCenter с вкладкой браузера: очередь, продолжение и завершение заявки."""
import sys
import types

import pytest

from courtmon import captcha_browser as CB
from courtmon import captcha_center as CC


class Tab:
    def __init__(self, ready=True, html="<html>готово</html>", error=None):
        self.ready, self.html, self.error = ready, html, error
        self.calls = []
        self.waits = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def call(self, method):
        self.calls.append(method)
        if self.error:
            raise self.error

    def wait(self, ready_js, timeout):
        self.waits.append((ready_js, timeout))
        return self.ready

    def eval(self, js, timeout=30):
        return self.html


class Chrome:
    key = "chrome-test"

    def __init__(self, tab):
        self.fake_tab = tab
        self.opened = []

    def tab(self, prefix, url):
        self.opened.append((prefix, url))
        return self.fake_tab


@pytest.fixture()
def cdp(monkeypatch):
    handed_off = []
    held = []

    class Guard:
        def __init__(self, key, reason):
            self.value = (key, reason)

        def __enter__(self):
            held.append(self.value)

        def __exit__(self, *args):
            return False

    module = types.ModuleType("courtmon.cdp")
    module.hold = lambda key, reason: Guard(key, reason)
    module.handoff = lambda tab, reason, url: handed_off.append((tab, reason, url))
    monkeypatch.setitem(sys.modules, "courtmon.cdp", module)
    return held, handed_off


def center(tmp_path):
    return CC.CaptchaCenter(tmp_path / "captcha.json")


def test_success_resolves_and_continues_before_tab_closes(tmp_path, cdp):
    held, handed_off = cdp
    cc = center(tmp_path)
    tab = Tab()
    stages = []

    def ready(tab_arg, html):
        rec = cc.pending()[0]
        stages.append((rec["state"], html))
        return html + "<div>хронология</div>"

    html = CB.run(Chrome(tab), "https://kad.arbitr.ru/Card/x", "ready", 10, "kad", "проверка КАД",
                  case_ref="A40-1/2026", on_ready=ready, center=cc)
    assert html.endswith("хронология</div>")
    assert stages == [("active", "<html>готово</html>")]
    assert tab.calls == ["Page.bringToFront"] and tab.waits[0][0] == "ready"
    assert held == [("chrome-test", "проверка КАД")] and len(handed_off) == 1
    assert not cc.pending() and cc.sources()["kad"]["resolved"] == 1
    assert cc.retry_wait("kad") == 0


def test_ui_activation_is_reused_by_waiting_monitor(tmp_path, cdp):
    cc = center(tmp_path)

    def open_from_ui(event, ticket):
        if event == "required":
            assert cc.activate(ticket["id"])

    cc.notifier = open_from_ui
    tab = Tab()
    assert "готово" in CB.run(Chrome(tab), "https://example.test/card", "ready", 10, "mos", "проверка",
                              center=cc)
    assert cc.sources()["mos"]["resolved"] == 1


def test_second_check_never_steals_foreground(tmp_path, cdp):
    cc = center(tmp_path)
    blocker = cc.request("mos", "https://example.test/other", reason="другая проверка")
    assert cc.activate(blocker["id"])
    now = [0.0]

    def clock():
        return now[0]

    def sleep(seconds):
        now[0] += seconds

    ch = Chrome(Tab())
    with pytest.raises(CB.BrowserCheckBusy):
        CB.run(ch, "https://kad.arbitr.ru/Card/x", "ready", 2, "kad", "проверка КАД",
               center=cc, sleep=sleep, clock=clock)
    assert ch.opened == [], "ожидающая проверка не открывала и не выводила вкладку"
    assert cc.get(blocker["id"])["state"] == "active"
    assert cc.sources()["kad"].get("failures", 0) == 0 and cc.retry_wait("kad") == 0
    assert cc.pending("kad")[0]["state"] == "waiting", "ручная кнопка сохраняет невостребованную заявку"


def test_same_ticket_active_worker_cannot_be_joined_or_expired(tmp_path, cdp):
    cc = center(tmp_path)
    ticket = cc.request("kad", "https://kad.arbitr.ru/Card/x")
    assert cc.activate(ticket["id"], "first-worker")
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    ch = Chrome(Tab())
    with pytest.raises(CB.BrowserCheckBusy):
        CB.run(ch, ticket["url"], "ready", 2, "kad", "проверка КАД",
               center=cc, sleep=sleep, clock=lambda: now[0])
    assert ch.opened == [], "второй worker не открыл параллельное чтение той же заявки"
    rec = cc.get(ticket["id"])
    assert rec["state"] == "active" and rec["owner"] == "first-worker"
    assert cc.retry_wait("kad") == 0


def test_timeout_saves_html_for_diagnostic_and_backs_off(tmp_path, cdp):
    cc = center(tmp_path)
    tab = Tab(ready=False, html="<html>капча</html>")
    with pytest.raises(CB.BrowserCheckError) as caught:
        CB.run(Chrome(tab), "https://example.test/card", "ready", 5, "mos", "проверка", center=cc)
    assert caught.value.html == "<html>капча</html>"
    rec = cc.get(caught.value.ticket_id)
    assert rec["state"] == "expired" and 59 < cc.retry_wait("mos") <= 60


def test_paused_source_rejects_new_series_before_tab_or_ticket(tmp_path, cdp):
    cc = center(tmp_path)
    failed = cc.request("kad", "https://kad.arbitr.ru/Card/old")
    cc.expire(failed["id"], "время истекло")
    assert cc.retry_wait("kad") > 0
    ch = Chrome(Tab())
    with pytest.raises(CB.BrowserCheckPaused) as caught:
        CB.run(ch, "https://kad.arbitr.ru/Card/new", "ready", 10, "kad", "проверка КАД", center=cc)
    assert caught.value.retry_wait > 0
    assert ch.opened == [], "во время паузы новая вкладка не открывается"
    assert cc.sources()["kad"]["requested"] == 1, "новая заявка во время паузы не создаётся"
    assert cc.pending("kad") == []


def test_existing_resume_ticket_is_allowed_during_source_pause(tmp_path, cdp):
    cc = center(tmp_path)
    url = "https://kad.arbitr.ru/Card/resume"
    resume = cc.request("kad", url, case_ref="A40-2/2026")
    failed = cc.request("kad", "https://kad.arbitr.ru/Card/failed")
    cc.expire(failed["id"], "время истекло")
    assert cc.retry_wait("kad") > 0
    html = CB.run(Chrome(Tab()), url, "ready", 10, "kad", "проверка КАД",
                  case_ref="A40-2/2026", center=cc)
    assert "готово" in html
    assert cc.get(resume["id"])["state"] == "resolved"
    assert cc.retry_wait("kad") == 0, "успешное завершение существующей заявки снимает паузу источника"


def test_browser_error_is_not_replaced_and_releases_queue(tmp_path, cdp):
    cc = center(tmp_path)
    failure = RuntimeError("браузер занят")
    with pytest.raises(RuntimeError, match="браузер занят"):
        CB.run(Chrome(Tab(error=failure)), "https://example.test/card", "ready", 5, "mos", "проверка",
               center=cc)
    assert not cc.pending()
    following = cc.request("kad", "https://kad.arbitr.ru/Card/x")
    assert cc.activate(following["id"]), "ошибка прежней вкладки не оставляет активную заявку-блокировку"


def test_run_stores_ready_condition_for_ui_resume(tmp_path, cdp):
    cc = center(tmp_path)
    url = "https://kad.arbitr.ru/Card/resume-ui"
    CB.run(Chrome(Tab()), url, "window.__cardReady === true", 10, "kad", "проверка КАД", center=cc)
    rec = next(iter(cc._tickets.values()))
    assert rec["ready_js"] == "window.__cardReady === true", \
        "условие готовности сохраняется: окно доводит заявку без живого worker"
