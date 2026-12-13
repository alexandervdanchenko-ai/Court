#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Kimi relay - ретранслятор MCP-коннекторов CourtMonitor с OAuth 2.1.

Публикует инструменты программы «Мониторинг судебных дел» (court-monitor, ego-browser) для облачных
агентов (Kimi) и завершает OAuth-цикл:
- RFC 9728 - метаданные защищённого ресурса и вызов 401 с resource_metadata;
- RFC 8414 - метаданные сервера авторизации;
- RFC 7591 - динамическая регистрация клиентов (Kimi регистрируется сам при подключении);
- OAuth 2.1 - authorization code + PKCE S256, публичный клиент (без секрета);
- доступ подтверждает владелец ретранслятора PIN-кодом (страница /authorize).

Программа на компьютере владельца подключается к ретранслятору сама (клиент туннеля,
courtmon/mcp_tunnel.py, ключ CourtMonitor.exe --mcp-tunnel) - входящие порты на её стороне
не нужны, достаточно исходящего соединения.

Запуск: python server.py relay.json
Только стандартная библиотека Python.
"""
import base64
import hashlib
import hmac
import html
import json
import queue
import secrets
import socket
import sqlite3
import ssl
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlencode, urlparse

ACCESS_TTL = 12 * 3600        # время жизни access token, с
REFRESH_TTL = 30 * 86400      # время жизни refresh token, с
CODE_TTL = 600                # время жизни authorization code, с
SCOPE = "mcp"                 # единственный scope: вызов инструментов MCP
INVOKE_TIMEOUT = 300          # максимум ожидания ответа клиента туннеля, с
MAX_BODY = 2 * 1024 * 1024    # предел тела HTTP-запроса и кадра туннеля
PING_EVERY = 30               # heartbeat туннеля, с
PING_STALE = 90               # соединение без pong считается мёртвым, с


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def ts() -> int:
    return int(time.time())


class TunnelError(Exception):
    """Нет подключённого клиента туннеля или обрыв соединения."""


# --------------------------------------------------------------------------- кадры туннеля
def recvn(sock, n):
    buf = b""
    while len(buf) < n:
        try:
            chunk = sock.recv(n - len(buf))
        except OSError:
            return None
        if not chunk:
            return None
        buf += chunk
    return buf


def read_frame(sock):
    hdr = recvn(sock, 4)
    if hdr is None:
        return None
    size = int.from_bytes(hdr, "big")
    if size <= 0 or size > MAX_BODY:
        raise TunnelError("недопустимый размер кадра")
    data = recvn(sock, size)
    if data is None:
        return None
    return json.loads(data.decode("utf-8"))


def write_frame(sock, obj):
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(data) > MAX_BODY:
        raise TunnelError("слишком большой кадр")
    sock.sendall(len(data).to_bytes(4, "big") + data)


# --------------------------------------------------------------------------- канал туннеля
class Conn:
    """Одно подключение клиента туннеля: вызовы инструментов и heartbeat."""

    def __init__(self, channel, sock, servers):
        self.channel = channel
        self.sock = sock
        self.servers = servers
        self.wlock = threading.Lock()
        self.alive = True
        self.next_id = 0
        self.boxes = {}
        self.last_pong = ts()

    def send(self, obj):
        with self.wlock:
            write_frame(self.sock, obj)

    def invoke(self, body, timeout):
        with self.channel.lock:
            self.next_id += 1
            rid = self.next_id
            box = queue.Queue(maxsize=1)
            self.boxes[rid] = box
        try:
            self.send({"id": rid, "invoke": body})
            return box.get(timeout=timeout)
        finally:
            with self.channel.lock:
                self.boxes.pop(rid, None)

    def reader(self):
        """Поток чтения кадров: ответы на вызовы и pong. Завершается при обрыве."""
        try:
            while True:
                obj = read_frame(self.sock)
                if obj is None:
                    break
                if "pong" in obj:
                    self.last_pong = ts()
                    continue
                if "id" in obj and ("status" in obj or "error" in obj):
                    with self.channel.lock:
                        box = self.boxes.get(obj["id"])
                    if box is None:
                        continue
                    if "error" in obj:
                        box.put((502, json.dumps({"error": obj["error"]}, ensure_ascii=False)))
                    else:
                        box.put((int(obj.get("status") or 200), obj.get("body") or ""))
        except (OSError, TunnelError, ValueError):
            pass
        finally:
            self.alive = False
            for name in self.servers:
                self.channel.drop(name, self)
            try:
                self.sock.close()
            except OSError:
                pass

    def shutdown(self):
        self.alive = False
        try:
            self.sock.close()
        except OSError:
            pass


class Channel:
    """Реестр подключённых клиентов туннеля (по одному активному на сервер)."""

    def __init__(self, relay):
        self.relay = relay
        self.lock = threading.Lock()
        self.conns = {}

    def register(self, name, conn):
        with self.lock:
            old = self.conns.get(name)
            self.conns[name] = conn
        if old is not None and old is not conn:
            old.shutdown()

    def drop(self, name, conn):
        with self.lock:
            if self.conns.get(name) is conn:
                self.conns.pop(name, None)

    def all_conns(self):
        seen, out = set(), []
        with self.lock:
            for conn in self.conns.values():
                if id(conn) not in seen and conn.alive:
                    seen.add(id(conn))
                    out.append(conn)
        return out

    def status(self):
        with self.lock:
            return {name: conn.alive for name, conn in self.conns.items()}

    def invoke(self, name, body, timeout=INVOKE_TIMEOUT):
        with self.lock:
            conn = self.conns.get(name)
        if conn is None or not conn.alive:
            raise TunnelError("клиент туннеля не подключён (запустите CourtMonitor.exe --mcp-tunnel)")
        return conn.invoke(body, timeout)

    def reap(self, older_than=PING_STALE):
        for conn in self.all_conns():
            if ts() - conn.last_pong > older_than:
                conn.shutdown()


# --------------------------------------------------------------------------- ядро ретранслятора
class Relay:
    """OAuth 2.1 и маршрутизация. Транспортно-независимо: тесты вызывают handle() напрямую."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.base = (cfg.get("base_url") or "").rstrip("/")
        if not self.base.startswith("https://"):
            raise ValueError("base_url должен начинаться с https://")
        self.servers = list(cfg.get("servers") or ("court-monitor", "ego-browser"))
        self.pin = (cfg.get("owner_pin_sha256") or "").strip().lower()
        self.db = sqlite3.connect(cfg.get("db_path", ":memory:"), check_same_thread=False)
        self.lock = threading.Lock()
        self._init_db()
        self.channel = Channel(self)
        self.sender = self.channel.invoke     # в тестах подменяется заглушкой

    def _init_db(self):
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS clients(
                client_id TEXT PRIMARY KEY, name TEXT, redirect TEXT, created INTEGER);
            CREATE TABLE IF NOT EXISTS codes(
                code TEXT PRIMARY KEY, client_id TEXT, redirect TEXT, challenge TEXT,
                resource TEXT, created INTEGER, used INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS tokens(
                access TEXT PRIMARY KEY, refresh TEXT, client_id TEXT, resource TEXT,
                created INTEGER, expires INTEGER, refresh_expires INTEGER);
            """
        )
        self.db.commit()

    def _q(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    # ---------------------------------------------------------------------- ответы
    @staticmethod
    def _json(status, obj, extra=None):
        heads = {"content-type": "application/json; charset=utf-8"}
        heads.update(extra or {})
        return status, heads, json.dumps(obj, ensure_ascii=False).encode("utf-8")

    @staticmethod
    def _html(status, text):
        return status, {"content-type": "text/html; charset=utf-8"}, text.encode("utf-8")

    @staticmethod
    def _form(body, headers):
        ctype = (headers.get("content-type") or headers.get("Content-Type") or "").split(";")[0].strip()
        if ctype and ctype != "application/x-www-form-urlencoded":
            raise ValueError("Content-Type должен быть application/x-www-form-urlencoded")
        data = parse_qs(body.decode("utf-8", "replace") if isinstance(body, bytes) else body)
        return {k: v[0] for k, v in data.items()}

    # ---------------------------------------------------------------------- маршрутизация
    def handle(self, method, target, headers, body):
        try:
            url = urlparse(target)
            path, query = url.path, parse_qs(url.query)
            if method == "GET" and path == "/.well-known/oauth-protected-resource":
                return self._protected_resource(query)
            if method == "GET" and path == "/.well-known/oauth-authorization-server":
                return self._as_metadata()
            if method == "POST" and path == "/register":
                return self._register(body, headers)
            if path == "/authorize":
                if method == "GET":
                    return self._authorize_page(query)
                if method == "POST":
                    return self._authorize_approve(self._form(body, headers))
            if method == "POST" and path == "/token":
                return self._token(self._form(body, headers))
            if method == "POST" and path.startswith("/mcp/"):
                return self._resource(path, headers, body)
            if method == "GET" and path == "/":
                return self._info()
            return self._json(404, {"error": "не найдено"})
        except TunnelError as ex:
            return self._json(503, {"error": "temporarily_unavailable", "error_description": str(ex)})
        except ValueError as ex:
            return self._json(400, {"error": "invalid_request", "error_description": str(ex)})

    # ---------------------------------------------------------------------- метаданные
    def _protected_resource(self, query):
        default_res = self.base + "/mcp/" + self.servers[0]
        resource = (query.get("resource") or [default_res])[0]
        if not resource.startswith(self.base + "/mcp/"):
            return self._json(400, {"error": "invalid_request", "error_description": "неизвестный ресурс"})
        return self._json(200, {
            "resource": resource,
            "authorization_servers": [self.base],
            "scopes_supported": [SCOPE],
            "bearer_methods_supported": ["header"],
        })

    def _as_metadata(self):
        return self._json(200, {
            "issuer": self.base,
            "authorization_endpoint": self.base + "/authorize",
            "token_endpoint": self.base + "/token",
            "registration_endpoint": self.base + "/register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": [SCOPE],
        })

    def _info(self):
        return self._json(200, {
            "name": "kimi-relay",
            "servers": self.servers,
            "connected": self.channel.status(),
            "clients": self._q("SELECT COUNT(*) c FROM clients").fetchone()[0],
        })

    # ---------------------------------------------------------------------- регистрация клиентов (RFC 7591)
    def _register(self, body, headers):
        try:
            req = json.loads(body.decode("utf-8", "replace") if isinstance(body, bytes) else body)
        except ValueError:
            return self._json(400, {"error": "invalid_client_metadata"})
        redirects = req.get("redirect_uris")
        if not isinstance(redirects, list) or not redirects:
            return self._json(400, {"error": "invalid_client_metadata",
                                    "error_description": "redirect_uris обязателен"})
        for red in redirects:
            u = urlparse(red)
            if u.scheme != "https" or not u.netloc:
                return self._json(400, {"error": "invalid_redirect_uri",
                                        "error_description": "разрешены только https-адреса: " + str(red)[:80]})
        client_id = b64u(secrets.token_bytes(16))
        self._q("INSERT INTO clients VALUES (?,?,?,?)",
                (client_id, str(req.get("client_name") or "")[:100], redirects[0], ts()))
        return self._json(201, {
            "client_id": client_id,
            "client_name": req.get("client_name") or "kimi",
            "redirect_uris": redirects,
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        })

    # ---------------------------------------------------------------------- авторизация (владелец + PIN)
    def _authorize_params(self, p):
        if p.get("response_type") != "code":
            raise ValueError("response_type должен быть code")
        row = self._q("SELECT redirect FROM clients WHERE client_id = ?", (p.get("client_id") or "",)).fetchone()
        if row is None:
            raise ValueError("неизвестный client_id")
        if p.get("redirect_uri") != row[0]:
            raise ValueError("redirect_uri не совпадает с зарегистрированным")
        if not p.get("code_challenge"):
            raise ValueError("code_challenge обязателен (PKCE)")
        if p.get("code_challenge_method") != "S256":
            raise ValueError("поддерживается только code_challenge_method S256")
        resource = p.get("resource") or (self.base + "/mcp/" + self.servers[0])
        if not resource.startswith(self.base + "/mcp/"):
            raise ValueError("неизвестный ресурс")
        return {
            "client_id": p["client_id"], "redirect_uri": p["redirect_uri"],
            "state": p.get("state") or "", "scope": p.get("scope") or SCOPE,
            "code_challenge": p["code_challenge"], "code_challenge_method": "S256",
            "resource": resource,
        }

    def _authorize_page(self, query):
        p = {k: v[0] for k, v in query.items()}
        try:
            ok = self._authorize_params(p)
        except ValueError as ex:
            return self._html(400, "<h1>Запрос отклонён</h1><p>" + html.escape(str(ex)) + "</p>")
        hidden = "".join('<input type="hidden" name="%s" value="%s">' % (k, html.escape(v, quote=True))
                         for k, v in ok.items())
        return self._html(200, PAGE.format(client=html.escape(ok["client_id"]),
                                           resource=html.escape(ok["resource"]),
                                           hidden=hidden, error=""))

    def _authorize_approve(self, p):
        try:
            ok = self._authorize_params(p)
        except ValueError as ex:
            return self._html(400, "<h1>Запрос отклонён</h1><p>" + html.escape(str(ex)) + "</p>")
        digest = hashlib.sha256((p.get("pin") or "").encode()).hexdigest()
        if not self.pin or not hmac.compare_digest(digest, self.pin):
            return self._html(403, PAGE.format(client=html.escape(ok["client_id"]),
                                               resource=html.escape(ok["resource"]),
                                               hidden="", error='<p class="err">Неверный PIN-код.</p>'))
        if p.get("decision") != "approve":
            return self._html(400, "<h1>Доступ не разрешён</h1>")
        code = b64u(secrets.token_bytes(24))
        self._q("INSERT INTO codes VALUES (?,?,?,?,?,?,0)",
                (code, ok["client_id"], ok["redirect_uri"], ok["code_challenge"], ok["resource"], ts()))
        loc = ok["redirect_uri"] + ("&" if "?" in ok["redirect_uri"] else "?") + \
            urlencode({"code": code, "state": ok["state"]})
        return 302, {"location": loc, "content-type": "text/plain; charset=utf-8"}, b""

    # ---------------------------------------------------------------------- токены
    def _issue(self, client_id, resource):
        access, refresh = b64u(secrets.token_bytes(32)), b64u(secrets.token_bytes(32))
        self._q("INSERT INTO tokens VALUES (?,?,?,?,?,?,?)",
                (hashlib.sha256(access.encode()).hexdigest(), hashlib.sha256(refresh.encode()).hexdigest(),
                 client_id, resource, ts(), ts() + ACCESS_TTL, ts() + REFRESH_TTL))
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_TTL,
                "refresh_token": refresh, "scope": SCOPE}

    def _token(self, p):
        grant = p.get("grant_type")
        if grant == "authorization_code":
            row = self._q("SELECT * FROM codes WHERE code = ?", (p.get("code") or "",)).fetchone()
            if row is None or row[6] or row[5] + CODE_TTL < ts():
                return self._json(400, {"error": "invalid_grant", "error_description": "код недействителен или истёк"})
            _, client_id, redirect, challenge, resource, created, used = row
            if client_id != p.get("client_id") or redirect != p.get("redirect_uri"):
                return self._json(400, {"error": "invalid_grant", "error_description": "код выдан другому клиенту"})
            digest = b64u(hashlib.sha256((p.get("code_verifier") or "").encode()).digest())
            if not hmac.compare_digest(digest, challenge):
                return self._json(400, {"error": "invalid_grant", "error_description": "неверный code_verifier (PKCE)"})
            self._q("UPDATE codes SET used = 1 WHERE code = ?", (p.get("code"),))
            return self._json(200, self._issue(client_id, resource))
        if grant == "refresh_token":
            row = self._q("SELECT * FROM tokens WHERE refresh = ?",
                          (hashlib.sha256((p.get("refresh_token") or "").encode()).hexdigest(),)).fetchone()
            if row is None or row[6] < ts():
                return self._json(400, {"error": "invalid_grant", "error_description": "refresh token недействителен"})
            access_hash, _, client_id, resource, created, expires, refresh_expires = row
            if client_id != p.get("client_id"):
                return self._json(400, {"error": "invalid_grant", "error_description": "токен выдан другому клиенту"})
            self._q("DELETE FROM tokens WHERE access = ?", (access_hash,))
            return self._json(200, self._issue(client_id, resource))
        return self._json(400, {"error": "unsupported_grant_type"})

    # ---------------------------------------------------------------------- ресурсы MCP
    def _challenge(self, resource):
        meta = self.base + "/.well-known/oauth-protected-resource?resource=" + quote(resource, safe="")
        head = 'Bearer realm="court-monitor-relay", resource="%s", resource_metadata="%s"' % (resource, meta)
        return self._json(401, {"error": "invalid_token"}, {"www-authenticate": head})

    def _resource(self, path, headers, body):
        name = path[len("/mcp/"):]
        if name not in self.servers:
            return self._json(404, {"error": "не найдено"})
        resource = self.base + path
        auth = headers.get("authorization") or headers.get("Authorization") or ""
        token = auth[7:].strip() if auth.startswith("Bearer ") else ""
        row = None
        if token:
            row = self._q("SELECT * FROM tokens WHERE access = ?",
                          (hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
        if row is None:
            return self._challenge(resource)
        access_hash, _, client_id, aud, created, expires, refresh_expires = row
        if expires < ts():
            self._q("DELETE FROM tokens WHERE access = ?", (access_hash,))
            return self._challenge(resource)
        if aud != resource:
            return self._json(403, {"error": "insufficient_scope",
                                    "error_description": "токен выдан для другого ресурса"})
        status, out = self.sender(name, body.decode("utf-8", "replace") if isinstance(body, bytes) else body,
                                  INVOKE_TIMEOUT)
        return status, {"content-type": "application/json; charset=utf-8"}, out.encode("utf-8")


PAGE = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>Доступ к CourtMonitor</title>
<style>
body{{font-family:"Segoe UI",Arial,sans-serif;max-width:560px;margin:60px auto;color:#222}}
h1{{font-size:20px}} p{{line-height:1.5}} .pin{{font-size:16px;padding:8px;width:240px}}
button{{font-size:16px;padding:9px 22px;cursor:pointer}} .err{{color:#a00}}
</style></head>
<body><h1>Запрос доступа к CourtMonitor</h1>
<p>Приложение <b>{client}</b> запрашивает доступ к инструментам <b>{resource}</b> через ваш ретранслятор.</p>
<p>Разрешить может только владелец. Введите PIN-код и нажмите «Разрешить».</p>
{error}
<form method="post" action="/authorize">{hidden}
<p><input class="pin" type="password" name="pin" placeholder="PIN-код владельца" autofocus></p>
<p><button type="submit" name="decision" value="approve">Разрешить</button></p>
</form></body></html>"""


# --------------------------------------------------------------------------- HTTP-обработчик
def make_handler(relay):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_GET(self):                       # noqa: N802 (имя из BaseHTTPRequestHandler)
            self._run("GET")

        def do_POST(self):                      # noqa: N802
            self._run("POST")

        def _run(self, method):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = 0
            if length > MAX_BODY:
                return self._respond(*relay._json(413, {"error": "слишком большой запрос"}))
            body = self.rfile.read(length) if length else b""
            headers = {k.lower(): v for k, v in self.headers.items()}
            status, heads, out = relay.handle(method, self.path, headers, body)
            self._respond(status, heads, out)

        def _respond(self, status, heads, out):
            if isinstance(out, str):
                out = out.encode("utf-8")
            self.send_response(status)
            for k, v in heads.items():
                self.send_header(k, v)
            self.send_header("content-length", str(len(out)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(out)

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), fmt % args))
            sys.stderr.flush()

    return Handler


# --------------------------------------------------------------------------- приём туннеля
def tunnel_session(relay, raw):
    """Одно подключение клиента туннеля: hello с ключом канала, затем вызовы."""
    try:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(relay.cfg["certfile"], relay.cfg.get("keyfile"))
        sock = ctx.wrap_socket(raw, server_side=True)
    except (ssl.SSLError, OSError, KeyError) as ex:
        print("туннель: TLS-рукопожатие не состоялось: %s" % ex, file=sys.stderr)
        try:
            raw.close()
        except OSError:
            pass
        return
    try:
        hello = read_frame(sock)
        if not hello or hello.get("hello") != relay.cfg.get("channel_token"):
            write_frame(sock, {"error": "нет доступа"})
            sock.close()
            return
        servers = [s for s in (hello.get("servers") or []) if s in relay.servers]
        if not servers:
            write_frame(sock, {"error": "неизвестные серверы"})
            sock.close()
            return
        conn = Conn(relay.channel, sock, servers)
        write_frame(sock, {"ok": True, "servers": servers})
        for name in servers:
            relay.channel.register(name, conn)
        print("туннель: клиент подключил %s" % ", ".join(servers), file=sys.stderr)
        conn.reader()                       # читает, пока соединение живо
    except (OSError, TunnelError, ValueError) as ex:
        print("туннель: соединение завершилось: %s" % ex, file=sys.stderr)
        try:
            sock.close()
        except OSError:
            pass


def accept_tunnels(relay):
    host = relay.cfg.get("tunnel_host", relay.cfg.get("host", "0.0.0.0"))
    port = int(relay.cfg.get("tunnel_port", 8443))
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(8)
    print("туннель: ожидание клиентов на %s:%s" % (host, port), file=sys.stderr)
    while True:
        raw, _ = srv.accept()
        threading.Thread(target=tunnel_session, args=(relay, raw), daemon=True).start()


def heartbeat(relay):
    n = 0
    while True:
        time.sleep(PING_EVERY)
        n += 1
        for conn in relay.channel.all_conns():
            try:
                conn.send({"ping": n})
            except OSError:
                conn.alive = False
        relay.channel.reap()


# --------------------------------------------------------------------------- запуск
def serve(cfg):
    relay = Relay(cfg)
    host = cfg.get("host", "0.0.0.0")
    port = int(cfg.get("port", 443))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cfg["certfile"], cfg.get("keyfile"))
    httpd = ThreadingHTTPServer((host, port), make_handler(relay))
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    threading.Thread(target=accept_tunnels, args=(relay,), daemon=True).start()
    threading.Thread(target=heartbeat, args=(relay,), daemon=True).start()
    print("kimi-relay: https://%s:%s слушает, серверы: %s" % (host, port, ", ".join(relay.servers)),
          file=sys.stderr)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def main(argv):
    if len(argv) == 3 and argv[1] == "--hash-pin":
        print(hashlib.sha256(argv[2].encode()).hexdigest())
        return 0
    if len(argv) != 2:
        print("запуск: python server.py relay.json", file=sys.stderr)
        print("PIN владельца в виде SHA-256: python server.py --hash-pin <пин>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as f:
        cfg = json.load(f)
    return serve(cfg)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
