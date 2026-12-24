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

DOC_URL = "https://www.mos-gorsud.ru/mgs/cases/docs/content/fixture-doc"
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


@pytest.fixture(autouse=True)
def _synthetic_loopback_boundary(request, monkeypatch):
    # The streaming tests use their own HTTP fixture; production never accepts loopback.
    if "server" not in request.fixturenames:
        return
    base = request.getfixturevalue("server")
    real = MG.canonical_doc_url
    monkeypatch.setattr(MG, "canonical_doc_url", lambda url: url if url.startswith(base + "/") else real(url))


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
        assert kw.get("stream") is True and kw.get("allow_redirects") is False
        self.resp.url = url
        self.resp.history = []
        return self.resp


def test_wrong_length_short_and_long(tmp_path):
    for got in ([b"a" * 50], [b"a" * 100, b"b" * 50]):
        r = FakeResp(got, {"Content-Type": "application/pdf", "Content-Length": "100"})
        with pytest.raises(SudrfError, match="не полностью"):
            MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт")
    assert everything(tmp_path) == []


def test_network_error_mid_stream_no_partial(tmp_path):
    r = FakeResp([b"a" * 70000], {"Content-Type": "application/pdf"},
                 boom=requests.exceptions.ChunkedEncodingError("обрыв"))
    with pytest.raises(SudrfError):
        MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт")
    assert everything(tmp_path) == []


def test_existing_file_untouched_on_failure(tmp_path, monkeypatch):
    from datetime import datetime
    from courtmon.monitor import safe_name
    old = tmp_path / (safe_name(f"{datetime.now():%Y-%m-%d} Акт") + ".pdf")
    old.write_bytes(b"old")
    r = FakeResp([b"new"], {"Content-Type": "application/pdf", "Content-Length": "10"})
    with pytest.raises(SudrfError):
        MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт")
    assert old.read_bytes() == b"old" and everything(tmp_path) == [old.name]
    r = FakeResp([b"new"], {"Content-Type": "application/pdf", "Content-Length": "3"})
    assert MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт").read_bytes() == b"new"   # как прежде: замена


def test_compressed_length_not_checked(tmp_path):
    raw = b"%PDF" + b"z" * 5000
    r = FakeResp([raw], {"Content-Type": "application/pdf", "Content-Encoding": "gzip",
                         "Content-Length": str(len(gzip.compress(raw)))})
    assert MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт").read_bytes() == raw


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
        MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт")
    assert not isinstance(ei.value, requests.RequestException)
    assert made and everything(tmp_path) == []


def test_write_atomic(tmp_path):
    p = tmp_path / "a.pdf"
    MG._write_atomic(p, b"data")
    assert p.read_bytes() == b"data" and everything(tmp_path) == ["a.pdf"]


# ---------- рецензия волн 1-2: D1 (повтор os.replace), D2 (остатки .part), D3 (короткое имя) ----------
def test_part_name_short_and_attrs(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(MG, "_set_attrs", lambda p, a: calls.append((Path(p).name, a)))
    seen = []
    real = MG._replace

    def spy(tmp, path, sleep=None):
        seen.append(tmp.name)
        return real(tmp, path, sleep)
    monkeypatch.setattr(MG, "_replace", spy)
    out = MG._write_atomic(tmp_path / ("я" * 100 + ".pdf"), b"x")
    assert out.read_bytes() == b"x"
    name = seen[0]
    assert name.startswith(".cm-") and name.endswith(".part") and len(name) < 25
    assert calls[0] == (name, MG._FILE_ATTRIBUTE_HIDDEN | MG._FILE_ATTRIBUTE_TEMPORARY)
    assert calls[1] == (name, MG._FILE_ATTRIBUTE_NORMAL)       # до переименования: итоговый файл не скрытый


def test_set_attrs_noop_off_windows(tmp_path):
    import sys
    p = tmp_path / "a"
    p.write_bytes(b"")
    if sys.platform != "win32":
        assert MG._set_attrs(p, MG._FILE_ATTRIBUTE_HIDDEN) is False
    assert MG._set_attrs(tmp_path / "нет", MG._FILE_ATTRIBUTE_HIDDEN) is False     # ошибка не исключение


def test_cleanup_only_own_stale_parts(tmp_path):
    import os
    import time
    old = time.time() - 2 * 3600
    own_new = tmp_path / ".cm-abc123.part"
    own_old = tmp_path / ".cm-zzz999.part"
    prev_fmt = tmp_path / ".2026-01-01 Решение.docx.ab_12cd3.part"
    foreign = [tmp_path / "фильм.part", tmp_path / ".другое.part", tmp_path / "Решение.pdf", tmp_path / ".cm-x.tmp"]
    for p in [own_new, own_old, prev_fmt, *foreign]:
        p.write_bytes(b"1")
    for p in [own_old, prev_fmt, *foreign]:
        os.utime(p, (old, old))
    sub = tmp_path / "sub"
    sub.mkdir()
    nested = sub / ".cm-nested.part"
    nested.write_bytes(b"1")
    os.utime(nested, (old, old))
    assert MG._cleanup_parts(tmp_path) == 2
    left = set(everything(tmp_path))
    assert own_old.name not in left and prev_fmt.name not in left
    assert own_new.name in left and all(p.name in left for p in foreign) and nested.exists()
    assert MG._cleanup_parts(tmp_path / "нет такой") == 0


def test_download_removes_stale_parts(tmp_path):
    import os
    import time
    stale = tmp_path / ".cm-oldone1.part"
    stale.write_bytes(b"obryv")
    t = time.time() - 7200
    os.utime(stale, (t, t))
    r = FakeResp([b"%PDF"], {"Content-Type": "application/pdf"})
    path = MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт")
    assert everything(tmp_path) == [path.name]


def _flaky_replace(monkeypatch, fails, target_busy=None):
    import os
    real = os.replace
    state = {"n": 0}

    def rep(src, dst):
        if target_busy is not None and Path(dst) == target_busy:
            raise PermissionError(13, "занят просмотрщиком")
        if state["n"] < fails:
            state["n"] += 1
            raise PermissionError(13, "занят OneDrive")
        return real(src, dst)
    monkeypatch.setattr(os, "replace", rep)
    monkeypatch.setattr(MG, "REPLACE_PAUSE", 0.001)
    return state


def test_replace_retries_on_permission_error(tmp_path, monkeypatch):
    st = _flaky_replace(monkeypatch, fails=3)
    r = FakeResp([b"%PDF-1"], {"Content-Type": "application/pdf"})
    path = MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт")
    assert st["n"] == 3 and path.read_bytes() == b"%PDF-1" and everything(tmp_path) == [path.name]


def test_busy_target_saved_under_free_name(tmp_path, monkeypatch):
    from datetime import datetime
    from courtmon.monitor import safe_name
    target = tmp_path / (safe_name(f"{datetime.now():%Y-%m-%d} Акт") + ".pdf")
    target.write_bytes(b"old")
    _flaky_replace(monkeypatch, fails=0, target_busy=target)
    r = FakeResp([b"%PDF-new"], {"Content-Type": "application/pdf"})
    path = MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт")
    assert path.name == target.stem + " (2).pdf" and path.read_bytes() == b"%PDF-new"
    assert target.read_bytes() == b"old" and sorted(everything(tmp_path)) == sorted([target.name, path.name])


def test_replace_gives_up_as_oserror_without_leftovers(tmp_path, monkeypatch):
    _flaky_replace(monkeypatch, fails=10 ** 6)
    r = FakeResp([b"%PDF"], {"Content-Type": "application/pdf"})
    with pytest.raises(PermissionError):
        MG.download_doc(FakeSess(r), DOC_URL, tmp_path, "Акт")
    assert everything(tmp_path) == []
