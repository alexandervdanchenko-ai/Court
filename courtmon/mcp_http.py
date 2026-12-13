"""HTTP-транспорт для коннекторов MCP (туннель, удалённые клиенты).

Тот же протокол JSON-RPC 2.0, что в stdio-режиме (courtmon/mcp_server.py), поверх HTTP:
POST / или /mcp - одно сообщение или пакет [...], ответ - JSON; GET / - подсказка. Без туннеля
слушает только 127.0.0.1; проверка ключа - заголовок Authorization: Bearer (ключ в файле
mcp-http.json рабочей папки программы или в переменной COURTMON_MCP_TOKEN). Для облачных
агентов адрес публикуется через туннель с OAuth-прослойкой - этот модуль даёт локальное
основание для такого туннеля.

Запуск: «CourtMonitor.exe --mcp-http» (сервер court-monitor) или «--mcp-ego-http»
(сервер ego-browser, courtmon/mcp_ego.py). Журнал - mcp-http.log (или mcp-http-<имя>.log).

Только стандартная библиотека Python.
"""
import json
import os
import re
import sys
import threading

from .mcp_server import COURT, PROTOCOL, _db, _log, _log_state, _LogStream, handle


def _log_name(srv_name):
    """Имя журнала HTTP-коннектора: у каждого сервера - свой файл (одновременно могут работать
    --mcp-http и --mcp-ego-http)."""
    return "mcp-http.log" if srv_name == "court-monitor" else \
        f"mcp-http-{re.sub(r'[^A-Za-z0-9_-]', '_', srv_name)}.log"


def http_token():
    """Ключ доступа к HTTP-коннекторам: переменная COURTMON_MCP_TOKEN или файл в рабочей папке программы
    (создаётся случайный, читается всеми коннекторами программы)."""
    import secrets
    tok = (os.environ.get("COURTMON_MCP_TOKEN") or "").strip()
    if tok:
        return tok
    from .paths import app_dir
    p = app_dir() / "mcp-http.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("token"):
            return data["token"]
    except (OSError, ValueError):
        pass
    tok = secrets.token_urlsafe(24)
    try:
        p.write_text(json.dumps({"token": tok}), encoding="utf-8")
        os.chmod(p, 0o600)
    except OSError:
        pass
    return tok


def _http_once(body, token=None, srv=None, db_factory=None):
    """Одно HTTP-сообщение: тело - JSON-RPC (объект или пакет [...]). Возвращает (код, объект для сериализации)."""
    try:
        msg = json.loads(body)
    except (TypeError, ValueError):
        return 400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "неверный JSON"}}
    factory = db_factory or _db
    if isinstance(msg, list):
        return 200, [x for x in (handle(m, factory, srv) for m in msg) if x is not None]
    out = handle(msg, factory, srv)
    return 200, out if out is not None else {}


def serve_http(host="127.0.0.1", port=0, token=None, srv=None, db_factory=None):
    """Тот же протокол JSON-RPC 2.0 поверх HTTP: POST / или /mcp - одно сообщение или пакет, ответ - JSON;
    GET / - подсказка. Без TLS и ключа слушает только 127.0.0.1; для удалённых клиентов - за туннелем с
    проверкой ключа (заголовок Authorization: Bearer). Возвращает (сервер, порт, токен); остановка - shutdown()."""
    import time
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    srv = srv or COURT
    token = token if token is not None else http_token()
    factory = db_factory or _db
    counter = {"n": 0}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):                                   # noqa: N802 (имя из BaseHTTPRequestHandler)
            if self.path not in ("/", "/mcp"):
                return self._reply(404, {"error": "не найдено"})
            if self.headers.get("Authorization", "") != "Bearer " + token:
                return self._reply(403, {"error": "нет доступа"})
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            body = self.rfile.read(length).decode("utf-8", "replace")
            t0 = time.time()
            code, out = _http_once(body, token, srv, factory)
            if code == 200:
                counter["n"] += 1
                _log(f"http #{counter['n']}: {(time.time() - t0):.1f} с")
            self._reply(code, out)

        def do_GET(self):                                    # noqa: N802
            self._reply(200, {"name": srv.name, "protocol": PROTOCOL, "transport": "http",
                              "hint": "POST / или /mcp - JSON-RPC 2.0 (MCP: initialize, tools/list, tools/call)"})

        def _reply(self, code, out):
            data = json.dumps(out, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("content-type", "application/json; charset=utf-8")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):                   # в журнал сервера, а не в stderr
            _log("http: " + (fmt % args))

    httpd = ThreadingHTTPServer((host, int(port or 0)), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, httpd.server_address[1], token


def main_http(srv=None, port=None):
    """HTTP-коннектор: тот же набор инструментов, что в stdio-режиме, поверх HTTP на 127.0.0.1 с ключом доступа.
    Адрес и ключ записываются в журнал; ключ - также в файле mcp-http.json рабочей папки. Наружу публикуется
    только через туннель (иначе остаётся локальным для программ на этом компьютере)."""
    srv = srv or COURT
    _log_state["name"] = _log_name(srv.name)
    sys.stdout = sys.stderr = _LogStream()
    mode = ""
    try:                                     # весь код - сразу, как в main() stdio-режима
        from . import preload as PL
        if getattr(PL, "required", lambda: True)():
            PL.preload(include_ui=False)
        else:
            mode = " (без предзагрузки кода)"
    except Exception:  # noqa
        pass
    local = threading.local()

    def factory():                        # своё подключение к базе в каждом потоке
        if getattr(local, "db", None) is None:
            local.db = _db()
        return local.db
    httpd, bound, token = serve_http(port=int(port or 0), srv=srv, db_factory=factory)
    _log(f"HTTP-сервер {srv.name} запущен{mode}: 127.0.0.1:{bound}, ключ - заголовок Authorization: Bearer "
         "(файл mcp-http.json рабочей папки)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
    return 0
