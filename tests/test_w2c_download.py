"""W2-C (Н12): потоковое скачивание документов mos-gorsud.ru во временный файл с атомарной заменой.
Сайты судов не используются: локальный http.server и подменённые ответы."""
import gzip
import http.server
import threading
import tracemalloc
from pathlib import Path

import pytest
import requests

from courtmon import mosgorsud as MG
from courtmon.sudrf import SudrfError

BIG = 50 * 1024 * 1024
BODY = b"%PDF-1.4\n" + bytes(range(256)) * 400


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _head(self, length=None, ctype="application/pdf", extra=()):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        if length is not None:
            self.send_header("Content-Length", str(length))
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()

    def do_GET(self):
        p = self.path
        if p == "/ok":
            self._head(len(BODY), extra=[("Content-Disposition", 'attachment; filename="act.docx"')])
            self.wfile.write(BODY)
        elif p == "/cut":                   # обещано 1 МБ, отдано полмегабайта, соединение закрыто
            self._head(1024 * 1024)
            self.wfile.write(b"x" * (512 * 1024))
            self.wfile.flush()
            self.close_connection = True
        elif p == "/big":
            self._head(BIG)
            block = b"\0" * (1024 * 1024)
            for _ in range(BIG // len(block)):
                self.wfile.write(block)
        elif p == "/html":
            self._head(len(b"<html></html>"), ctype="text/html")
            self.wfile.write(b"<html></html>")
        elif p == "/err":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
        elif p == "/empty":
            self._head(0)
        else:
            self.send_response(500)
            self.end_headers()


@pytest.fixture(scope="module")
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


class Sess:
    def __init__(self):
        self.s = requests.Session()
        self.s.trust_env = False        # без прокси окружения: только локальный сервер


def everything(folder: Path):
    return sorted(p.name for p in folder.iterdir()) if folder.exists() else []


def test_success(server, tmp_path):
    path = MG.download_doc(Sess(), server + "/ok", tmp_path, "Решение")
    assert path.read_bytes() == BODY
    assert path.suffix == ".docx" and path.name.endswith("Решение.docx")
    assert everything(tmp_path) == [path.name]          # временного файла не осталось


def test_cut_in_the_middle_leaves_no_file(server, tmp_path):
    with pytest.raises(SudrfError):
        MG.download_doc(Sess(), server + "/cut", tmp_path, "Решение")
    assert everything(tmp_path) == []


def test_html_and_http_error_unchanged(server, tmp_path):
    with pytest.raises(SudrfError, match="вернул страницу"):
        MG.download_doc(Sess(), server + "/html", tmp_path, "Решение")
    with pytest.raises(SudrfError, match="ошибкой 404"):
        MG.download_doc(Sess(), server + "/err", tmp_path, "Решение")
    with pytest.raises(SudrfError):
        MG.download_doc(Sess(), server + "/empty", tmp_path, "Решение")
    assert everything(tmp_path) == []


def test_big_file_memory_does_not_grow(server, tmp_path):
    tracemalloc.start()
    try:
        tracemalloc.reset_peak()
        path = MG.download_doc(Sess(), server + "/big", tmp_path, "Большой")
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert path.stat().st_size == BIG
    assert peak < 8 * 1024 * 1024, f"пиковая память {peak} байт при файле {BIG}"


# ---------- подменённые ответы: проверка длины, сжатие, ошибки диска ----------
class FakeResp:
    def __init__(self, chunks, headers, status=200, boom=None):
        self.chunks, self.headers, self.status_code, self.boom = chunks, headers, status, boom

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, n):
        for c in self.chunks:
            yield c
        if self.boom:
            raise self.boom


class FakeSess:
    def __init__(self, resp):
        self.resp = resp
        self.s = self

    def get(self, url, **kw):
        assert kw.get("stream") is True
        return self.resp


def test_wrong_length_short_and_long(tmp_path):
    for got in ([b"a" * 50], [b"a" * 100, b"b" * 50]):
        r = FakeResp(got, {"Content-Type": "application/pdf", "Content-Length": "100"})
        with pytest.raises(SudrfError, match="не полностью"):
            MG.download_doc(FakeSess(r), "u", tmp_path, "Акт")
    assert everything(tmp_path) == []


def test_network_error_mid_stream_no_partial(tmp_path):
    r = FakeResp([b"a" * 70000], {"Content-Type": "application/pdf"},
                 boom=requests.exceptions.ChunkedEncodingError("обрыв"))
    with pytest.raises(SudrfError):
        MG.download_doc(FakeSess(r), "u", tmp_path, "Акт")
    assert everything(tmp_path) == []


def test_existing_file_untouched_on_failure(tmp_path, monkeypatch):
    from datetime import datetime
    from courtmon.monitor import safe_name
    old = tmp_path / (safe_name(f"{datetime.now():%Y-%m-%d} Акт") + ".pdf")
    old.write_bytes(b"old")
    r = FakeResp([b"new"], {"Content-Type": "application/pdf", "Content-Length": "10"})
    with pytest.raises(SudrfError):
        MG.download_doc(FakeSess(r), "u", tmp_path, "Акт")
    assert old.read_bytes() == b"old" and everything(tmp_path) == [old.name]
    r = FakeResp([b"new"], {"Content-Type": "application/pdf", "Content-Length": "3"})
    assert MG.download_doc(FakeSess(r), "u", tmp_path, "Акт").read_bytes() == b"new"   # как прежде: замена


def test_compressed_length_not_checked(tmp_path):
    raw = b"%PDF" + b"z" * 5000
    r = FakeResp([raw], {"Content-Type": "application/pdf", "Content-Encoding": "gzip",
                         "Content-Length": str(len(gzip.compress(raw)))})
    assert MG.download_doc(FakeSess(r), "u", tmp_path, "Акт").read_bytes() == raw


def test_disk_error_propagates_as_oserror(tmp_path, monkeypatch):
    class Bad:
        def write(self, b):
            raise OSError(28, "No space left on device")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    made = []

    def tmp_beside(path):
        p = path.with_name(".x.part")
        p.write_bytes(b"")
        made.append(p)
        return Bad(), p
    monkeypatch.setattr(MG, "_tmp_beside", tmp_beside)
    r = FakeResp([b"abc"], {"Content-Type": "application/pdf"})
    with pytest.raises(OSError) as ei:
        MG.download_doc(FakeSess(r), "u", tmp_path, "Акт")
    assert not isinstance(ei.value, requests.RequestException)
    assert made and everything(tmp_path) == []


def test_write_atomic(tmp_path):
    p = tmp_path / "a.pdf"
    MG._write_atomic(p, b"data")
    assert p.read_bytes() == b"data" and everything(tmp_path) == ["a.pdf"]
