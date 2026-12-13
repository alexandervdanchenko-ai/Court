"""HTTP-транспорт для коннекторов MCP (Kimi, удалённые клиенты).

Тот же протокол JSON-RPC 2.0, что в stdio-режиме (courtmon/mcp_server.py), поверх HTTP:
POST / или /mcp - одно сообщение или пакет [...], ответ - JSON; GET / - подсказка. Без туннеля
слушает только 127.0.0.1; проверка ключа - заголовок Authorization: Bearer (ключ в файле
mcp-http.json рабочей папки программы или в переменной COURTMON_MCP_TOKEN). Для облачных
агентов адрес публикуется через туннель с OAuth-прослойкой - этот модуль даёт локальное
основание для такого туннеля.

Запуск: «CourtMonitor.exe --mcp-http» (сервер court-monitor), «--mcp-ego-http» (сервер
ego-browser, courtmon/mcp_ego.py) или «--mcp-http-all» - оба сервера одним процессом на
фиксированных портах 127.0.0.1 (адреса записываются в файл mcp-http.json; их читает
courtmon/kimi_mcp.py для настройки Kimi Work/Kimi Code). Журнал - mcp-http.log
(или mcp-http-<имя>.log).

Только стандартная библиотека Python.
"""
import json
import os
import re
import sys
import threading

from .mcp_server import COURT, PROTOCOL, _db, _log, _log_state, _LogStream, handle

DEFAULT_PORT = 8765        # court-monitor в режиме --mcp-http-all (Kimi Work/Kimi Code)
DEFAULT_EGO_PORT = 8766    # ego-browser в режиме --mcp-http-all


def _log_name(srv_name):
    """Имя журнала HTTP-коннектора: у каждого сервера - свой файл (одновременно могут работать
    --mcp-http и --mcp-ego-http)."""
    return "mcp-http.log" if srv_name == "court-monitor" else \
        f"mcp-http-{re.sub(r'[^A-Za-z0-9_-]', '_', srv_name)}.log"


def _load_state():
    """Состояние HTTP-коннекторов (ключ, адреса запущенных серверов) из файла рабочей папки программы."""
    from .paths import app_dir
    try:
        data = json.loads((app_dir() / "mcp-http.json").read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


def _save_state(data):
    from .paths import app_dir
    p = app_dir() / "mcp-http.json"
    try:
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(p, 0o600)
    except OSError:
        pass


def save_server_state(name, port):
    """Записать адрес запущенного сервера: courtmon/kimi_mcp.py читает его для настройки Kimi."""
    data = _load_state()
    servers = data.setdefault("servers", {})
    servers[name] = {"port": int(port), "url": "http://127.0.0.1:%d/mcp" % int(port)}
    _save_state(data)


def http_token():
    """Ключ доступа к HTTP-коннекторам: переменная COURTMON_MCP_TOKEN или файл в рабочей папке программы
    (создаётся случайный, читается всеми коннекторами программы)."""
    import secrets
    tok = (os.environ.get("COURTMON_MCP_TOKEN") or "").strip()
    if tok:
        return tok
    data = _load_state()
    if data.get("token"):
        return data["token"]
    tok = secrets.token_urlsafe(24)
    data["token"] = tok
    _save_state(data)
    return tok


def _preload_for_http():
    """Весь код - сразу, как в main() stdio-режима; возвращает суффикс для строки журнала."""
    mode = ""
    try:
        from . import preload as PL
        if getattr(PL, "required", lambda: True)():
            PL.preload(include_ui=False)
        else:
            mode = " (без предзагрузки кода)"
    except Exception:  # noqa
        pass
    return mode


def _thread_factory():
    """Своё подключение к базе в каждом потоке обработки запросов."""
    local = threading.local()

    def factory():
        if getattr(local, "db", None) is None:
            local.db = _db()
        return local.db
    return factory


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
    mode = _preload_for_http()
    factory = _thread_factory()
    httpd, bound, token = serve_http(port=int(port or 0), srv=srv, db_factory=factory)
    save_server_state(srv.name, bound)
    _log(f"HTTP-сервер {srv.name} запущен{mode}: 127.0.0.1:{bound}, ключ - заголовок Authorization: Bearer "
         "(файл mcp-http.json рабочей папки)")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.shutdown()
    return 0


def main_http_both(port_court=None, port_ego=None):
    """Оба HTTP-коннектора (court-monitor и ego-browser) одним процессом на 127.0.0.1 - основа для
    Kimi Work/Kimi Code (адреса записываются в файл mcp-http.json; их читает courtmon/kimi_mcp.py)."""
    from .mcp_ego import EGO
    _log_state["name"] = "mcp-http.log"
    sys.stdout = sys.stderr = _LogStream()
    pc = int(port_court or os.environ.get("COURTMON_MCP_PORT") or DEFAULT_PORT)
    pe = int(port_ego or os.environ.get("COURTMON_MCP_EGO_PORT") or DEFAULT_EGO_PORT)
    mode = _preload_for_http()
    factory = _thread_factory()
    httpd1, bound1, _ = serve_http(port=pc, srv=COURT, db_factory=factory)
    save_server_state(COURT.name, bound1)
    httpd2, bound2, _ = serve_http(port=pe, srv=EGO, db_factory=factory)
    save_server_state(EGO.name, bound2)
    _log(f"HTTP-коннекторы запущены{mode}: court-monitor - 127.0.0.1:{bound1}, ego-browser - 127.0.0.1:{bound2}")
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        httpd1.shutdown()
        httpd2.shutdown()
    return 0
