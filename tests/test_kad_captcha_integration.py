"""КАД подключён к общей очереди только после реального обнаружения проверки браузера."""
import contextlib
import sys
import types

import pytest

from courtmon import captcha_browser as CB
from courtmon import captcha_center as CC
from courtmon import kad


URL = "https://kad.arbitr.ru/Card/7c689983-b9ae-45ef-9692-553d13396cc4"


class Tab:
    def __init__(self, browser, foreground=False):
        self.browser, self.foreground = browser, foreground

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def navigate(self, url, timeout=40):
        self.browser.navigated.append(url)

    def wait(self, _ready, _timeout):
        return self.browser.ready if self.foreground else False

    def call(self, method):
        self.browser.foreground_calls.append(method)

    def eval(self, js, timeout=30):
        if js == kad.CAPTCHA_JS:
            return not self.foreground
        if js == kad.EXPAND_JS:
            self.browser.expanded += 1
            return ""
        return self.browser.card_html if self.foreground else "<html>проверка</html>"


class Chrome:
    key = "chrome-kad-test"

    def __init__(self):
        self.ready = True
        self.card_html = "<html>kad.arbitr.ru карточка</html>"
        self.navigated, self.foreground_calls = [], []
        self.foreground_opened = 0
        self.expanded = 0

    def running(self):
        return True

    def background_tab(self):
        return Tab(self)

    def tab(self, _prefix, _url):
        self.foreground_opened += 1
        return Tab(self, foreground=True)


def install_browser(monkeypatch, chrome):
    cdp = types.ModuleType("courtmon.cdp")
    cdp.Chrome = lambda _profile, _port: chrome
    cdp.hold = lambda _key, _reason: contextlib.nullcontext()
    cdp.handoff = lambda *_args: True
    gas = types.ModuleType("courtmon.gas")
    gas.profile_dir = lambda: "profile"
    monkeypatch.setitem(sys.modules, "courtmon.cdp", cdp)
    monkeypatch.setitem(sys.modules, "courtmon.gas", gas)


def test_kad_captcha_resolves_and_expands_chronology(tmp_path, monkeypatch):
    chrome = Chrome()
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)
    html = kad._browser_html(9223, URL)
    assert html == chrome.card_html
    assert chrome.foreground_opened == 1 and chrome.foreground_calls == ["Page.bringToFront"]
    assert chrome.expanded == 1, "хронология раскрыта в той же вкладке до завершения заявки"
    assert not cc.pending() and cc.sources()["kad"]["resolved"] == 1
    assert cc.sources()["kad"]["requested"] == 1


def test_kad_timeout_becomes_actionable_error_and_backoff(tmp_path, monkeypatch):
    chrome = Chrome()
    chrome.ready = False
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)
    with pytest.raises(kad.KadError, match="пройдите её"):
        kad._browser_html(9223, URL, visible_wait=1)
    assert not cc.pending() and cc.sources()["kad"]["failures"] == 1
    assert 59 < cc.retry_wait("kad") <= 60


def test_kad_busy_error_does_not_fall_back_to_direct_http(monkeypatch):
    chrome = Chrome()
    install_browser(monkeypatch, chrome)

    def busy(*_args, **_kwargs):
        raise CB.BrowserCheckBusy("другая проверка")

    monkeypatch.setattr(CB, "run", busy)
    with pytest.raises(kad.KadError, match="другой проверки"):
        kad._browser_html(9223, URL)


def test_kad_normal_background_card_creates_no_ticket(tmp_path, monkeypatch):
    chrome = Chrome()

    class ReadyBackground(Tab):
        def wait(self, _ready, _timeout):
            return True

        def eval(self, js, timeout=30):
            if js == kad.CAPTCHA_JS:
                return False
            if js == kad.EXPAND_JS:
                return ""
            return chrome.card_html

    chrome.background_tab = lambda: ReadyBackground(chrome)
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)
    assert kad._browser_html(9223, URL) == chrome.card_html
    assert cc.sources() == {} and chrome.foreground_opened == 0
