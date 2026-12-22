"""Скачивание актов КАД перехватом ответа Fetch (план 0.69.0, п. 1) - сквозная проверка на настоящем
Chrome без окна и локальном сервере вместо kad.arbitr.ru: адрес файла открывает сама вкладка как обычную
страницу (для сайта это штатный запрос браузера, проверку браузера сайт обрабатывает сам - её ответ
продолжается), тело ответа читает протокол. Проверка пропускается без Chrome."""
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from courtmon import cdp, kad

PDF = b"%PDF-1.4\n" + os.urandom(200_000) + b"\n%%EOF\n"
# страница-просмотрщик: ссылка на PDF в data-атрибуте (браузер её сам не запрашивает)
VIEWER = (b'<!doctype html><html><body>'
          b'<a data="/Document/Pdf/x/y/a.pdf?isAddStamp=True">file</a></body></html>')
# страница проверки браузера: после неё сайт сам повторно открывает адрес файла (meta refresh)
CHALLENGE = (b'<!doctype html><html><head>'
             b'<meta http-equiv="refresh" content="0; url=/Document/Pdf/x/y/a.pdf?isAddStamp=True">'
             b'</head><body>checking browser</body></html>')


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_BROWSER_STATE", str(tmp_path / "browser-state"))


@pytest.fixture()
def site():
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/Document/Pdf/"):
                body, ctype = PDF, "application/pdf"
            elif self.path.startswith("/Kad/PdfDocument/"):
                body, ctype = VIEWER, "text/html"
            elif self.path.startswith("/check/"):
                body, ctype = CHALLENGE, "text/html"
            else:
                body, ctype = b"<html><body>kad</body></html>", "text/html"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture()
def env(site, monkeypatch):
    """kad на локальном сайте: шаблоны перехвата - адреса этого сервера; газ - профиль окна проверки."""
    cdp.set_engine("chrome")
    monkeypatch.setattr(kad, "BASE", site)
    monkeypatch.setattr(kad, "INTERCEPT_PATTERNS", ("*127.0.0.1*",))
    calls, evals = [], []
    orig_call, orig_eval = cdp.Tab.call, cdp.Tab.eval

    def call(self, method, timeout=60, **params):
        calls.append(method)
        return orig_call(self, method, timeout=timeout, **params)

    def ev(self, js, timeout=60):
        evals.append(js[:40])
        return orig_eval(self, js, timeout=timeout)

    monkeypatch.setattr(cdp.Tab, "call", call)
    monkeypatch.setattr(cdp.Tab, "eval", ev)
    yield calls, evals
    cdp.set_engine(None)


def _act(url):
    return kad.ArbAct(ext_id="1", name="Определение", date="01.12.2026", url=url)


def test_intercept_downloads_pdf_end_to_end(browser, site, tmp_path, monkeypatch, env):
    calls, evals = env
    monkeypatch.setattr("courtmon.gas.profile_dir", lambda: browser.profile)
    folder = tmp_path / "_ВХОДЯЩИЕ"
    path = kad.download_act(None, _act(site + "/Document/Pdf/x/y/a.pdf?isAddStamp=True"),
                            folder, browser.port)
    assert path.read_bytes() == PDF
    assert [p.name for p in folder.iterdir()] == [path.name]           # ни одного .part
    assert "Fetch.enable" in calls and "Fetch.getResponseBody" in calls
    assert "Fetch.disable" in calls
    assert not any(c.startswith("(async (u, k)") for c in evals)       # порционный fetch не понадобился


def test_intercept_viewer_page_then_inner_pdf(browser, site, tmp_path, monkeypatch, env):
    monkeypatch.setattr("courtmon.gas.profile_dir", lambda: browser.profile)
    monkeypatch.setattr(kad, "INTERCEPT_TOTAL_S", 6)                   # страницу просмотра ждать недолго
    folder = tmp_path / "_ВХОДЯЩИЕ"
    path = kad.download_act(None, _act(site + "/Kad/PdfDocument/x/y/a.pdf"), folder, browser.port)
    assert path.read_bytes() == PDF
    assert [p.name for p in folder.iterdir()] == [path.name]


def test_intercept_challenge_page_reloads_into_pdf(browser, site, tmp_path, monkeypatch, env):
    """Страница проверки браузера продолжается; сайт обрабатывает её сам и повторно открывает адрес файла -
    программа читает уже ответ с PDF (людей фоновое скачивание не ждёт)."""
    monkeypatch.setattr("courtmon.gas.profile_dir", lambda: browser.profile)
    folder = tmp_path / "_ВХОДЯЩИЕ"
    path = kad.download_act(None, _act(site + "/check/a.pdf"), folder, browser.port)
    assert path.read_bytes() == PDF
    assert [p.name for p in folder.iterdir()] == [path.name]
