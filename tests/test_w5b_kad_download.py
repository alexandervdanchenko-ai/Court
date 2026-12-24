"""W5-B: акты КАД - передача из вкладки порциями и атомарная запись (переходящая задача №4).

Настоящий Chrome без окна и локальный сервер вместо kad.arbitr.ru; проверка браузера и капча КАД не обходятся -
файл по-прежнему запрашивает сама вкладка (fetch с credentials)."""
import base64
import json
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from courtmon import cdp, kad
from courtmon import mosgorsud as MG

PDF = b"%PDF-1.4\n" + os.urandom(3 * kad.ACT_CHUNK + 12345) + b"\n%%EOF\n"
FIXTURE_URL = "https://kad.arbitr.ru/Document/Pdf/12345678-1234-1234-1234-123456789abc/aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa/a.pdf"


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("COURTMON_BROWSER_STATE", str(tmp_path / "browser-state"))


@pytest.fixture()
def site():
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.endswith("/denied.pdf"):
                self.send_response(403)
                self.end_headers()
                return
            if self.path.startswith("/Document/Pdf/"):
                body, ctype = PDF, "application/pdf"
            elif self.path.startswith("/Kad/PdfDocument/"):
                body = b'<html><body><iframe src="/Document/Pdf/x/y/a.pdf?isAddStamp=True"></iframe></body></html>'
                ctype = "text/html"
            elif self.path.startswith("/denied"):
                self.send_response(403)
                self.end_headers()
                return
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


def _act(url):
    return kad.ArbAct(ext_id="y", name="Определение", date="01.12.2026", url=url)


def test_download_act_streams_and_replaces(browser, site, tmp_path, monkeypatch):
    cdp.set_engine("chrome")
    monkeypatch.setattr(kad, "BASE", site)
    monkeypatch.setattr("courtmon.gas.profile_dir", lambda: browser.profile)
    calls = []
    orig = cdp.Tab.eval

    def spy(self, js, timeout=60):
        calls.append(js[:40])
        return orig(self, js, timeout)
    monkeypatch.setattr(cdp.Tab, "eval", spy)
    try:
        folder = tmp_path / "_ВХОДЯЩИЕ"
        path = kad.download_act(None, _act(site + "/Kad/PdfDocument/x/y/a.pdf"), folder, browser.port)
    finally:
        cdp.set_engine(None)
    assert path.read_bytes() == PDF
    assert [p.name for p in folder.iterdir()] == [path.name]           # ни одного .part
    assert sum(1 for c in calls if c.startswith("((k, o, n)")) == 4     # 3 полных порции и остаток
    assert any(c.startswith("((k) => { if (window.__cmActs) delete") for c in calls)   # буфер вкладки освобождён


def test_fetch_pdf_to_rejects_html_and_errors(browser, site, tmp_path, monkeypatch):
    monkeypatch.setattr(kad, "BASE", site)
    out = tmp_path / "out"
    out.mkdir()
    with browser.background_tab(site + "/") as t:
        assert t.wait(kad._ready_on(site), 10)
        assert kad._fetch_pdf_to(t, site + "/Kad/PdfDocument/x/y/a.pdf", out / "a.pdf") == (None, "html")
        path, why = kad._fetch_pdf_to(t, site + "/Document/Pdf/x/y/denied.pdf", out / "a.pdf")
        assert path is None and "403" in why
        assert t.eval("Object.keys(window.__cmActs || {}).length") == 0
    assert list(out.iterdir()) == []


class FakeTab:
    """Вкладка-имитация: выполняет FETCH_KEEP_JS / CHUNK_JS / DROP_JS над байтами data."""

    def __init__(self, data, cut_at=None, fail_at=None):
        self.data, self.cut_at, self.fail_at = data, cut_at, fail_at
        self.kept = {}
        self.sent = 0

    def eval(self, js, timeout=60):
        args = json.loads("[" + js[js.rindex("})(") + 3:-1] + "]")
        if js.startswith(kad.FETCH_KEEP_JS[:20]):
            self.kept[args[1]] = self.data
            return {"size": len(self.data), "type": "application/pdf",
                    "head": base64.b64encode(self.data[:256]).decode(),
                    "url": args[0], "redirected": False}
        if js.startswith(kad.CHUNK_JS[:20]):
            k, o, n = args
            if self.fail_at is not None and o >= self.fail_at:
                raise cdp.CdpError("Связь с браузером прервана")
            if self.cut_at is not None and o >= self.cut_at:
                return None                       # вкладка перезагрузилась - буфера нет
            self.sent += 1
            return base64.b64encode(self.kept[k][o:o + n]).decode()
        if "delete window.__cmActs" in js:
            self.kept.pop(args[0], None)
            return True
        raise AssertionError(js[:60])


def test_interrupted_transfer_leaves_no_file(tmp_path):
    dest = tmp_path / "a.pdf"
    dest.write_bytes(b"old")                      # прежний файл с тем же именем не портится
    t = FakeTab(PDF, cut_at=2 * kad.ACT_CHUNK)
    path, why = kad._fetch_pdf_to(t, FIXTURE_URL, dest)
    assert path is None and "не полностью" in why
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.pdf"] and dest.read_bytes() == b"old"
    assert t.kept == {}                           # буфер во вкладке освобождён
    t = FakeTab(PDF, fail_at=kad.ACT_CHUNK)
    with pytest.raises(cdp.CdpError):
        kad._fetch_pdf_to(t, FIXTURE_URL, dest)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.pdf"] and t.kept == {}


def test_disk_error_is_oserror_and_part_removed(tmp_path, monkeypatch):
    real = MG._tmp_beside
    made = []

    def tmp_beside(path):
        f, tmp = real(path)
        made.append(tmp)

        class Bad:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                f.close()

            def write(self, b):
                raise OSError(28, "No space left on device")
        return Bad(), tmp
    monkeypatch.setattr(MG, "_tmp_beside", tmp_beside)
    with pytest.raises(OSError):
        kad._fetch_pdf_to(FakeTab(PDF), FIXTURE_URL, tmp_path / "a.pdf")
    assert made and not made[0].exists() and list(tmp_path.iterdir()) == []


def test_busy_target_saved_beside(tmp_path, monkeypatch):
    dest = tmp_path / "a.pdf"
    dest.write_bytes(b"old")
    real = os.replace

    def replace(a, b):
        if str(b) == str(dest):
            raise PermissionError(13, "занят")
        return real(a, b)
    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(MG, "REPLACE_PAUSE", 0)
    path, why = kad._fetch_pdf_to(FakeTab(PDF), FIXTURE_URL, dest)
    assert path.name == "a (2).pdf" and path.read_bytes() == PDF and dest.read_bytes() == b"old"


def test_own_stale_part_cleaned(tmp_path):
    old = tmp_path / ".cm-abc.part"
    old.write_bytes(b"x")
    os.utime(old, (1, 1))
    foreign = tmp_path / "чужой.part"
    foreign.write_bytes(b"y")
    os.utime(foreign, (1, 1))
    path, _ = kad._fetch_pdf_to(FakeTab(PDF), FIXTURE_URL, tmp_path / "a.pdf")
    assert not old.exists() and foreign.exists() and path.read_bytes() == PDF


def test_kad_never_requests_site_outside_browser():
    """Скачивание и чтение КАД - только во вкладке браузера: в kad.py нет прямых HTTP-запросов."""
    import inspect
    src = inspect.getsource(kad)
    assert not re.search(r"requests\.(get|post)|session\.s\.get|urlopen", src)
