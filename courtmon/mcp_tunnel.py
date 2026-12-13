"""Клиент туннеля: CourtMonitor подключается к ретранслятору наружу и исполняет его запросы.

    CourtMonitor.exe --mcp-tunnel

Пара работа «ретранслятор + клиент» публикует MCP-коннекторы программы (court-monitor, ego-browser)
для облачных агентов (Kimi), которые требуют удалённый адрес и OAuth (см. tools/kimi-relay/server.py).
Входящие порты на этом компьютере не нужны: соединение открывается отсюда и держится постоянно.

Настройка - файл mcp-tunnel.json рабочей папки программы:
    {"url": "https://relay.example.com", "tunnel": "relay.example.com:8443",
     "token": "<ключ канала как на ретрансляторе>", "servers": ["court-monitor", "ego-browser"]}
или переменные среды COURTMON_TUNNEL_URL и COURTMON_TUNNEL_TOKEN. Журнал - mcp-tunnel.log.
"""
import json
import os
import socket
import ssl
import sys
import threading
import time

from .mcp_server import _db, _log, _log_state, _LogStream

KNOWN = ("court-monitor", "ego-browser")
_MAX = 2 * 1024 * 1024


def _server(name):
    if name == "court-monitor":
        from .mcp_server import COURT
        return COURT
    if name == "ego-browser":
        from .mcp_ego import EGO
        return EGO
    raise ValueError("неизвестный сервер: " + str(name))


def _cfg():
    from .paths import app_dir
    data = {}
    try:
        data = json.loads((app_dir() / "mcp-tunnel.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    url = (os.environ.get("COURTMON_TUNNEL_URL") or data.get("url") or "").strip()
    token = (os.environ.get("COURTMON_TUNNEL_TOKEN") or data.get("token") or "").strip()
    tunnel = (data.get("tunnel") or "").strip()
    servers = [s for s in (data.get("servers") or KNOWN) if s in KNOWN]
    return url.rstrip("/"), token, tunnel, servers or list(KNOWN)


def _recvn(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def _read_frame(sock):
    hdr = _recvn(sock, 4)
    if hdr is None:
        return None
    size = int.from_bytes(hdr, "big")
    if size <= 0 or size > _MAX:
        raise ValueError("недопустимый размер кадра")
    data = _recvn(sock, size)
    if data is None:
        return None
    return json.loads(data.decode("utf-8"))


def _write_frame(sock, wlock, obj):
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(data) > _MAX:
        raise ValueError("слишком большой кадр")
    with wlock:
        sock.sendall(len(data).to_bytes(4, "big") + data)


def main_tunnel():
    _log_state["name"] = "mcp-tunnel.log"
    sys.stdout = sys.stderr = _LogStream()
    url, token, tunnel, servers = _cfg()
    if not url or not token:
        _log("туннель не настроен: файл mcp-tunnel.json (url, token, tunnel) в рабочей папке "
             "или переменные COURTMON_TUNNEL_URL и COURTMON_TUNNEL_TOKEN")
        return 2
    host, _, port = tunnel.partition(":")
    if not host:
        host, _, p = url.split("://", 1)[-1].split("/")[0].partition(":")
        port = p or "443"
    port = int(port or 443)
    mode = ""
    try:                                     # весь код - сразу, как в mcp_http.main_http
        from . import preload as PL
        if getattr(PL, "required", lambda: True)():
            PL.preload(include_ui=False)
        else:
            mode = " (без предзагрузки кода)"
    except Exception:  # noqa
        pass
    local = threading.local()

    def factory():                       # своё подключение к базе в каждом потоке
        if getattr(local, "db", None) is None:
            local.db = _db()
        return local.db

    from .mcp_http import _http_once
    delay = 2
    sock = None
    while True:
        try:
            _log("подключение к туннелю %s:%s%s" % (host, port, mode))
            ctx = ssl.create_default_context()
            sock = ctx.wrap_socket(socket.create_connection((host, port), timeout=30),
                                   server_hostname=host)
            sock.settimeout(None)
            wlock = threading.Lock()
            _write_frame(sock, wlock, {"hello": token, "servers": servers})
            hello = _read_frame(sock)
            if not hello or not hello.get("ok"):
                _log("ретранслятор отклонил подключение: " + json.dumps(hello, ensure_ascii=False))
                return 3
            _log("туннель установлен: %s; серверы: %s" % (url, ", ".join(hello.get("servers") or servers)))
            delay = 2
            while True:
                obj = _read_frame(sock)
                if obj is None:
                    break
                if "ping" in obj:
                    _write_frame(sock, wlock, {"pong": obj["ping"]})
                    continue
                if "invoke" not in obj:
                    continue
                rid = obj.get("id")
                try:
                    code, out = _http_once(obj.get("invoke") or "", None, _server(obj.get("server") or ""),
                                           factory)
                    _write_frame(sock, wlock,
                                 {"id": rid, "status": code, "body": json.dumps(out, ensure_ascii=False)})
                except Exception as ex:  # noqa - ответ об ошибке вместо обрыва туннеля
                    _log("ошибка вызова: %s" % ex)
                    _write_frame(sock, wlock, {"id": rid, "error": str(ex)})
        except KeyboardInterrupt:
            return 0
        except (OSError, ValueError) as ex:
            _log("туннель прерван: %s" % ex)
        try:
            if sock is not None:
                sock.close()
        except OSError:
            pass
        sock = None
        _log("повторное подключение через %s с" % delay)
        time.sleep(delay)
        delay = min(delay * 2, 300)
