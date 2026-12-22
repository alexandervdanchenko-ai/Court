"""Скачивание актов КАД перехватом ответа Fetch (план 0.69.0, п. 1): тело читается протоколом браузера,
страница проверки браузера продолжается и обрабатывается сайтом сама; исполнитель без домена Fetch -
прежний fetch внутри вкладки (флаг снимается один раз за серию).

Проверяется без браузера: вкладка-имитация отдаёт перехваченные ответы протокола; mosgorsud и cdp
подменяются в sys.modules на время проверки (как принято в тестах репозитория)."""
import base64
import os
import secrets
import sys
import types
from pathlib import Path

import pytest

from courtmon import kad

PDF = b"%PDF-1.4\n" + os.urandom(12345) + b"\n%%EOF\n"
HTML = b'<!doctype html><html><head><title>pravocaptcha</title></head><body>check</body></html>'


@pytest.fixture()
def deps(monkeypatch):
    """Заглушки mosgorsud (атомарная запись на настоящей ФС) и cdp (CdpError)."""
    mg = types.ModuleType("courtmon.mosgorsud")

    def tmp_beside(path):
        path = Path(path)
        tmp = path.with_name(f".cm-{secrets.token_hex(4)}.part")
        return open(tmp, "wb"), tmp

    def replace_file(tmp, dest):
        dest = Path(dest)
        try:
            os.replace(tmp, dest)
            return dest
        except PermissionError:                       # целевой файл занят: рядом, как mosgorsud.replace_file
            alt = dest.with_name(dest.stem + " (2)" + dest.suffix)
            os.replace(tmp, alt)
            return alt

    def _unlink(p):
        try:
            Path(p).unlink()
        except OSError:
            pass

    mg.tmp_beside, mg.replace_file, mg._unlink = tmp_beside, replace_file, _unlink
    cdp = types.ModuleType("courtmon.cdp")
    cdp.CdpError = type("CdpError", (Exception,), {})
    monkeypatch.setitem(sys.modules, "courtmon.mosgorsud", mg)
    monkeypatch.setitem(sys.modules, "courtmon.cdp", cdp)
    import courtmon
    monkeypatch.setattr(courtmon, "mosgorsud", mg, raising=False)
    monkeypatch.setattr(courtmon, "cdp", cdp, raising=False)
    return cdp.CdpError


def _paused(rid, body, ctype="application/pdf", status=200, length=None):
    headers = [{"name": "Content-Type", "value": ctype}]
    if length is not None:
        headers.append({"name": "Content-Length", "value": str(length)})
    ev = {"method": "Fetch.requestPaused",
          "params": {"requestId": rid, "request": {"url": "https://kad.arbitr.ru/Document/Pdf/x/y/a.pdf"},
                     "responseStatusCode": status, "responseHeaders": headers}}
    return ev, body


class FakeTab:
    """Вкладка-имитация для домена Fetch: очередь перехваченных ответов (событие, тело)."""

    def __init__(self, events=(), fail_enable=False):
        self.calls = []
        self._events = list(events)
        self.fail_enable = fail_enable
        self.last_paused = None

    def call(self, method, timeout=60, **params):
        self.calls.append((method, params))
        if method == "Fetch.enable":
            if self.fail_enable:
                from courtmon.cdp import CdpError
                raise CdpError("Fetch.enable: 'Fetch.enable' wasn't found")
            return {}
        if method in ("Fetch.disable", "Page.enable", "Fetch.continueRequest", "Fetch.failRequest"):
            return {}
        if method == "Page.navigate":
            return {}
        if method == "Fetch.getResponseBody":
            ev = self.last_paused
            if ev is None or ev[1] is None:
                from courtmon.cdp import CdpError
                raise CdpError("Fetch.getResponseBody: No resource with given id")
            return {"body": base64.b64encode(ev[1]).decode(), "base64Encoded": True}
        raise AssertionError(method)

    def wait_for(self, pred, timeout=15):
        while self._events:
            ev = self._events.pop(0)
            if pred(ev[0]):
                self.last_paused = ev
                return ev[0]
        return None

    def methods(self, name):
        return [params for method, params in self.calls if method == name]


def test_pdf_response_saved_atomically_and_browser_download_aborted(deps, tmp_path):
    tab = FakeTab([_paused("r1", PDF)])
    path, why = kad._fetch_pdf_intercept(tab, "https://kad.arbitr.ru/Document/Pdf/x/y/a.pdf", tmp_path / "a.pdf")
    assert why == "" and path.read_bytes() == PDF
    assert [p.name for p in tmp_path.iterdir()] == [path.name]          # ни одного .part
    enable = tab.methods("Fetch.enable")
    assert enable and [p["urlPattern"] for p in enable[0]["patterns"]] == list(kad.INTERCEPT_PATTERNS)
    assert tab.methods("Fetch.getResponseBody") == [{"requestId": "r1"}]
    assert tab.methods("Fetch.failRequest") == [{"requestId": "r1", "errorReason": "Aborted"}]
    assert tab.methods("Fetch.continueRequest") == []                   # PDF браузер повторно не загружает
    assert len(tab.methods("Fetch.disable")) == 1


def test_challenge_page_continued_and_pdf_read_next(deps, tmp_path):
    tab = FakeTab([_paused("r1", HTML, ctype="text/html"), _paused("r2", PDF)])
    path, why = kad._fetch_pdf_intercept(tab, "https://kad.arbitr.ru/Document/Pdf/x/y/a.pdf", tmp_path / "a.pdf")
    assert why == "" and path.read_bytes() == PDF
    assert tab.methods("Fetch.continueRequest") == [{"requestId": "r1"}]    # проверку обрабатывает сам сайт
    assert tab.methods("Fetch.getResponseBody") == [{"requestId": "r1"}, {"requestId": "r2"}]
    assert tab.methods("Fetch.failRequest") == [{"requestId": "r2", "errorReason": "Aborted"}]


def test_redirect_continued_without_body_read(deps, tmp_path):
    tab = FakeTab([_paused("r1", None, status=302), _paused("r2", PDF)])
    path, why = kad._fetch_pdf_intercept(tab, "https://kad.arbitr.ru/Document/Pdf/x/y/a.pdf", tmp_path / "a.pdf")
    assert why == "" and path.read_bytes() == PDF
    assert tab.methods("Fetch.continueRequest") == [{"requestId": "r1"}]
    assert tab.methods("Fetch.getResponseBody") == [{"requestId": "r2"}]    # у перенаправления тело не читается


def test_unsupported_when_fetch_enable_fails(deps, tmp_path):
    tab = FakeTab(fail_enable=True)
    assert kad._fetch_pdf_intercept(tab, "u", tmp_path / "a.pdf") == (None, "unsupported")
    assert tab.methods("Page.navigate") == []                           # до навигации дело не дошло
    assert list(tmp_path.iterdir()) == []


def test_unsupported_when_no_paused_events(deps, tmp_path):
    tab = FakeTab()
    assert kad._fetch_pdf_intercept(tab, "u", tmp_path / "a.pdf") == (None, "unsupported")
    assert len(tab.methods("Page.navigate")) == 1                       # вкладка открыла адрес
    assert len(tab.methods("Fetch.disable")) == 1
    assert list(tmp_path.iterdir()) == []


def test_oversized_content_length_fails_before_body_read(deps, tmp_path):
    tab = FakeTab([_paused("r1", b"", length=kad.ACT_MAX + 1)])
    path, why = kad._fetch_pdf_intercept(tab, "u", tmp_path / "a.pdf")
    assert path is None and "неверный размер" in why
    assert tab.methods("Fetch.getResponseBody") == []                   # тело не читается
    assert tab.methods("Fetch.failRequest") == [{"requestId": "r1", "errorReason": "Aborted"}]
    assert list(tmp_path.iterdir()) == []


def test_body_read_failure_continues_and_waits_next(deps, tmp_path):
    tab = FakeTab([_paused("r1", None), _paused("r2", PDF)])
    path, why = kad._fetch_pdf_intercept(tab, "u", tmp_path / "a.pdf")
    assert why == "" and path.read_bytes() == PDF
    assert tab.methods("Fetch.continueRequest") == [{"requestId": "r1"}]


def test_only_challenge_pages_give_html_reason(deps, tmp_path):
    tab = FakeTab([_paused("r1", HTML, ctype="text/html")])
    path, why = kad._fetch_pdf_intercept(tab, "u", tmp_path / "a.pdf")
    assert path is None and why == "html"                               # повод включить прежнее сообщение
    assert tab.methods("Fetch.continueRequest") == [{"requestId": "r1"}]
    assert list(tmp_path.iterdir()) == []


def test_pdf_try_falls_back_to_tab_fetch_once(deps, tmp_path, monkeypatch):
    calls = {"intercept": [], "legacy": []}
    monkeypatch.setattr(kad, "_fetch_pdf_intercept",
                        lambda tab, url, dest: (calls["intercept"].append(url), (None, "unsupported"))[1])
    sentinel = tmp_path / "a.pdf"

    def legacy(tab, url, dest):
        calls["legacy"].append(url)
        return sentinel, ""
    monkeypatch.setattr(kad, "_fetch_pdf_to", legacy)
    tab = object()
    assert kad._pdf_try(tab, "u1", tmp_path / "a.pdf", True) == (sentinel, "", False)
    assert calls == {"intercept": ["u1"], "legacy": ["u1"]}             # fallback сразу после "unsupported"
    assert kad._pdf_try(tab, "u2", tmp_path / "a.pdf", False) == (sentinel, "", False)
    assert calls["intercept"] == ["u1"]                                 # второй адрес - уже без перехвата
    assert calls["legacy"] == ["u1", "u2"]


def test_pdf_try_keeps_intercept_result(deps, tmp_path, monkeypatch):
    monkeypatch.setattr(kad, "_fetch_pdf_intercept", lambda tab, url, dest: (None, "html"))
    legacy = []
    monkeypatch.setattr(kad, "_fetch_pdf_to", lambda tab, url, dest: legacy.append(url) or (None, "x"))
    assert kad._pdf_try(object(), "u", tmp_path / "a.pdf", True) == (None, "html", True)
    assert legacy == []                                                 # не-unsupported: fallback не нужен


def test_kad_has_no_direct_http():
    """Перехват - тоже работа вкладки: прямых HTTP-запросов из кода программы в kad.py по-прежнему нет."""
    import inspect
    import re
    src = inspect.getsource(kad)
    assert not re.search(r"requests\.(get|post)|session\.s\.get|urlopen", src)
