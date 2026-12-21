"""Мосгорсуд и точка входа подключены к общей очереди ручных проверок браузера."""
import ast
import contextlib
import pathlib
import sys
import types

import pytest

from courtmon import captcha_browser as CB
from courtmon import captcha_center as CC

try:
    from courtmon import mosgorsud as M
except ModuleNotFoundError as ex:  # локальный частичный срез; в полном репозитории используется настоящий sudrf
    if ex.name != "courtmon.sudrf":
        raise
    sudrf = types.ModuleType("courtmon.sudrf")
    sudrf.BeautifulSoup = None
    sudrf.CaseCard = type("CaseCard", (), {})
    sudrf.Event = type("Event", (), {})
    sudrf.SudrfError = type("SudrfError", (Exception,), {})
    sys.modules["courtmon.sudrf"] = sudrf
    from courtmon import mosgorsud as M


URL = "https://www.mos-gorsud.ru/rs/butyrskij/services/cases/civil/details/test"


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
        if js == M.CAPTCHA_JS:
            return not self.foreground
        if self.foreground and self.browser.ready:
            return self.browser.card_html
        return "<html>Я не робот</html>"


class Chrome:
    key = "chrome-mos-test"

    def __init__(self):
        self.ready = True
        self.card_html = '<html><div class="card-sud">карточка</div></html>'
        self.navigated, self.foreground_calls = [], []
        self.foreground_opened = 0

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


def test_mos_captcha_resolves_in_same_tab(tmp_path, monkeypatch):
    chrome = Chrome()
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)
    assert M._browser_html(9223, URL) == chrome.card_html
    assert chrome.foreground_opened == 1 and chrome.foreground_calls == ["Page.bringToFront"]
    assert not cc.pending() and cc.sources()["mos"]["resolved"] == 1


def test_mos_timeout_saves_snapshot_and_backs_off(tmp_path, monkeypatch):
    chrome = Chrome()
    chrome.ready = False
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)
    snapshots = []
    monkeypatch.setattr(M, "_snapshot_html", lambda html, url, what: snapshots.append((html, url, what)))
    with pytest.raises(M.SudrfError, match="пройдите её"):
        M._browser_html(9223, URL, visible_wait=1)
    assert snapshots == [("<html>Я не робот</html>", URL, "проверка «Я не робот» не пройдена")]
    assert not cc.pending() and cc.sources()["mos"]["failures"] == 1
    assert 59 < cc.retry_wait("mos") <= 60


def test_mos_busy_is_actionable_error(tmp_path, monkeypatch):
    chrome = Chrome()
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)

    def busy(*_args, **_kwargs):
        raise CB.BrowserCheckBusy("другая проверка")

    monkeypatch.setattr(CB, "run", busy)
    with pytest.raises(M.SudrfError, match="другой проверки"):
        M._browser_html(9223, URL)


def test_mos_paused_source_reports_retry_time_without_snapshot(tmp_path, monkeypatch):
    chrome = Chrome()
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)

    def paused(*_args, **_kwargs):
        raise CB.BrowserCheckPaused("сайт на паузе", retry_wait=299.0)

    monkeypatch.setattr(CB, "run", paused)
    snapshots = []
    monkeypatch.setattr(M, "_snapshot_html", lambda *args: snapshots.append(args))
    with pytest.raises(M.SudrfError, match="приостановлен.*повтор через 5 мин"):
        M._browser_html(9223, URL)
    assert snapshots == [], "пауза - не неудача проверки: снимок страницы и повторная пауза не нужны"


def test_mos_normal_background_card_creates_no_ticket(tmp_path, monkeypatch):
    chrome = Chrome()

    class ReadyBackground(Tab):
        def wait(self, _ready, _timeout):
            return True

        def eval(self, js, timeout=30):
            return False if js == M.CAPTCHA_JS else chrome.card_html

    chrome.background_tab = lambda: ReadyBackground(chrome)
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)
    assert M._browser_html(9223, URL) == chrome.card_html
    assert cc.sources() == {} and chrome.foreground_opened == 0


@pytest.mark.parametrize("failure", ["busy", "timeout"])
def test_mos_failed_manual_check_never_falls_back_to_direct_http(tmp_path, monkeypatch, failure):
    chrome = Chrome()
    install_browser(monkeypatch, chrome)
    cc = CC.CaptchaCenter(tmp_path / "captcha.json")
    monkeypatch.setattr(CC, "_default", cc)
    if failure == "busy":
        def run(*_args, **_kwargs):
            raise CB.BrowserCheckBusy("другая проверка")
        monkeypatch.setattr(CB, "run", run)
    else:
        chrome.ready = False
    monkeypatch.setattr(M, "_snapshot_html", lambda *_args: None)

    class Session:
        def __init__(self):
            self.direct = 0

        def get(self, *_args, **_kwargs):
            self.direct += 1
            raise AssertionError("повторный прямой запрос запрещён после timeout/busy")

    session = Session()
    with pytest.raises(M.SudrfError):
        M.fetch(session, URL, 9223)
    assert session.direct == 0


def test_main_installs_captcha_center_immediately_after_window():
    source = (pathlib.Path(__file__).parents[1] / "main.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    main_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
    window_at = next(i for i, n in enumerate(main_fn.body)
                     if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call)
                     and isinstance(n.value.func, ast.Name) and n.value.func.id == "MainWindow")
    import_at = window_at + 1
    install_at = window_at + 2
    assert isinstance(main_fn.body[import_at], ast.ImportFrom)
    assert main_fn.body[import_at].module == "courtmon"
    assert [a.name for a in main_fn.body[import_at].names] == ["ui_captcha"]
    call = main_fn.body[install_at].value
    assert isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
    assert call.func.attr == "install" and isinstance(call.args[0], ast.Name) and call.args[0].id == "w"
