"""Веб-версия программы: интерфейс в браузере, рассчитанный на телефон (iPhone), с входом по паролю.

Программа поднимает небольшой веб-сервер на компьютере (порт web_port, по умолчанию 8912). Доступ откуда угодно —
через туннель Cloudflare (cloudflared, бесплатно, без настройки роутера и без белого IP-адреса): программа сама
скачивает cloudflared.exe, запускает его и получает адрес вида https://….trycloudflare.com. Адрес меняется при каждом
запуске туннеля (в том числе после обновления программы) — программа показывает его в «Настройках» → «Веб-версия»,
присылает владельцу в Telegram и выдаёт по команде бота /web.

В веб-версии доступно всё, кроме настроек программы: реестр дел и карточки дел (движение, сроки, акты, суммы,
исполнительные листы, стороны, план к заседанию, файлы, сводка «Анализ дела», телефоны суда), журнал изменений
с фильтром по видам, сроки, исполнительные листы, ГАС «Правосудие», личный кабинет mos-gorsud.ru, телефоны судов,
калькулятор по ст. 236 ТК РФ, поиск по материалам дел, проверка дел, добавление дела по ссылке. Вход на портал
ГАС «Правосудие» и в личный кабинет mos-gorsud.ru выполняет программа на компьютере (как и прежде).

Сервер — стандартная библиотека Python (ThreadingHTTPServer): каждый запрос обслуживается в своём потоке со своим
подключением к базе.
"""
import hashlib
import hmac
import json
import mimetypes
import re
import secrets
import subprocess
import sys
import threading
import time
import weakref
from functools import wraps
from datetime import datetime, timedelta
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from . import personal_test_scope as _test_scope

COOKIE = "cmweb"
DEFAULT_PORT = 8912
ACTOR = "Веб-версия"
CLOUDFLARED_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
TUNNEL_RE = re.compile(r"https://(?!api\.)[a-z0-9-]+\.trycloudflare\.com")
MAX_BODY = 2 * 1024 * 1024
MAX_FILE = 60 * 1024 * 1024
WATCH_FIRST = 90          # первая проверка адреса туннеля после запуска, с
WATCH_EVERY = 300         # далее — каждые 5 минут
WATCH_FAILS = 3           # столько неудач подряд — и туннель перезапускается
_WEB_TRANSFER_UNCERTAIN = ("Передача запроса проверки не подтверждена. Не повторяйте запрос: "
                           "сначала проверьте состояние программы и журнал изменений.")


def _reserved_test_path(path):
    parts = str(path or "").replace("/", "\\").casefold().split("\\")
    return _test_scope.TEST_DIRECTORY.casefold() in parts


def _deny_reserved_path(path):
    if _reserved_test_path(path):
        raise _test_scope.PersonalTestScopeError("Веб-версия персональной тестовой редакции не принадлежит рабочей программе.")


def _db():
    _test_scope.deny_unverified_external_operation()
    from .db import Database
    from .paths import db_path
    return Database(db_path())


def log(text):
    _test_scope.deny_unverified_external_operation()
    try:
        from .paths import app_dir
        with (app_dir() / "web.log").open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {text}\n")
    except Exception:  # noqa
        pass


# ====================================================================== настройки
def cfg(db):
    _test_scope.deny_unverified_external_operation()
    g = db.get_setting
    try:
        port = int(g("web_port", str(DEFAULT_PORT)) or DEFAULT_PORT)
    except ValueError:
        port = DEFAULT_PORT
    return {"enabled": g("web_enabled", "0") == "1", "password": g("web_password", "") or "",
            "tunnel": g("web_tunnel", "1") == "1", "lan": g("web_lan", "0") == "1", "port": port}


def secret(db):
    _test_scope.deny_unverified_external_operation()
    s = db.get_setting("web_secret", "")
    if not s:
        s = secrets.token_hex(16)
        db.set_setting("web_secret", s)
    return s


def token(db):
    """Значение cookie входа: зависит от пароля — после смены пароля прежние входы недействительны."""
    _test_scope.deny_unverified_external_operation()
    pw = cfg(db)["password"]
    return hmac.new(secret(db).encode(), ("v1:" + pw).encode("utf-8"), hashlib.sha256).hexdigest()


# ====================================================================== ownership of admitted Web work
class _WebAdmission:
    """Reversible admission only; it is NOT a server or tunnel shutdown.

    An owner is reserved before a worker can run, including idle/keep-alive
    connections. Already admitted work may delegate to a child; unrelated new
    work cannot enter after freeze. Unknown legacy ownership stays a blocker.
    """
    def __init__(self):
        self._lock = threading.Lock()
        self._local = threading.local()
        self._epoch = None
        self._owners = {}
        self._unknown = set()
        self._serving_listeners = {}
        self._owned_owner = self._owned_outer = None
        self._owned_stage = None
        self._owned_listener = None
        self._owned_seen = weakref.WeakSet()

    def reserve(self, kind, inherit=False, unique=False):
        with self._lock:
            if unique and kind in self._owners.values():
                return None
            parent = getattr(self._local, "owner", None)
            if self._epoch is not None:
                if self._owned_owner is not None:
                    # During staged cancellation no newly inherited callbacks
                    # may enter, even from the proven idle listener. Outer
                    # release alone cannot reopen admission.
                    if self._owned_outer.is_set():
                        if self._owned_stage != "ready":
                            self._unknown.add("owned-early-open")
                        return None
                    if self._owned_stage != "paused":
                        return None
                if not (inherit and parent in self._owners):
                    return None
            ticket = object()
            self._owners[ticket] = kind
            return ticket

    def _release(self, ticket):
        with self._lock:
            if self._owned_owner is not None and ticket not in self._owners:
                self._unknown.add("owned-release-unknown")
            self._owners.pop(ticket, None)
            self._serving_listeners.pop(ticket, None)

    def unknown(self, reason):
        with self._lock:
            self._unknown.add(reason)

    def current_listener_ticket(self):
        with self._lock:
            ticket = getattr(self._local, "owner", None)
            return ticket if self._owners.get(ticket) == "listener" else None

    def listener_heartbeat(self, ticket, server):
        # Called from the listener's actual serve loop, not from bind/start.
        with self._lock:
            if (self._owners.get(ticket) != "listener"
                    or getattr(self._local, "owner", None) is not ticket):
                self._unknown.add("listener-identity")
                return
            old = self._serving_listeners.get(ticket)
            if old is not None and old is not server:
                self._unknown.add("listener-identity")
                return
            self._serving_listeners[ticket] = server

    def listener_left_loop(self, ticket, server):
        with self._lock:
            if self._serving_listeners.get(ticket) is server:
                self._serving_listeners.pop(ticket, None)

    def _run(self, ticket, work):
        previous = getattr(self._local, "owner", None)
        self._local.owner = ticket
        try:
            return work()
        finally:
            self._local.owner = previous
            self._release(ticket)

    def start_thread(self, kind, work, name, inherit=True):
        ticket = self.reserve(kind, inherit=inherit)
        if ticket is None:
            return False
        try:
            thread = threading.Thread(target=lambda: self._run(ticket, work),
                                      daemon=True, name=name)
        except BaseException:
            self._release(ticket)  # constructor failed, no thread was started
            raise
        try:
            thread.start()
        except BaseException:
            # A failed start must not certify that the target never ran.
            self.unknown("thread-start")
            raise
        return True

    def freeze(self):
        with self._lock:
            if self._epoch is not None:
                return None
            self._epoch = object()
            return self._epoch

    def drained(self, epoch):
        with self._lock:
            return (epoch is not None and self._epoch is epoch
                    and not self._owners and not self._unknown)

    def _local_proof_locked(self, server):
        if self._unknown:
            return None
        if server is None:
            return (None, None) if not self._owners and not self._serving_listeners else None
        if len(self._owners) != 1 or len(self._serving_listeners) != 1:
            return None
        ticket, kind = next(iter(self._owners.items()))
        return (server, ticket) if kind == "listener" and self._serving_listeners.get(ticket) is server else None

    def local_quiescent(self, epoch, server):
        """Frozen, no active Web work except one proven serving local listener."""
        with self._lock:
            return (epoch is not None and self._epoch is epoch
                    and self._local_proof_locked(server) is not None)

    def cancel(self, epoch):
        with self._lock:
            if epoch is None or self._epoch is not epoch or self._owned_owner is not None:
                return False
            self._epoch = None
            return True

    def _matches_owned(self, owner, epoch, outer):
        return (type(owner) is object and owner is self._owned_owner
                and epoch is not None and epoch is self._epoch
                and outer is self._owned_outer)

    def claim_owned(self, owner, outer):
        """Optional reversible ownership bound to a single external Event."""
        with self._lock:
            if type(owner) is not object or type(outer) is not threading.Event or outer.is_set():
                return None
            if self._epoch is not None:
                return self._epoch if self._matches_owned(owner,self._epoch,outer) else None
            if outer in self._owned_seen:
                return None
            self._owned_seen.add(outer)
            self._epoch = object()
            self._owned_owner,self._owned_outer=owner,outer
            self._owned_stage="paused"
            self._owned_listener=None
            return self._epoch

    def _owned_closed_locked(self, owner, epoch, outer):
        if not self._matches_owned(owner,epoch,outer):
            return False
        if outer.is_set():
            self._unknown.add("owned-early-open")
            return False
        return not self._unknown

    def owned_local_quiescent(self, owner, epoch, outer, server):
        with self._lock:
            return (self._owned_closed_locked(owner,epoch,outer)
                    and self._owned_stage=="paused"
                    and self._local_proof_locked(server) is not None)

    def prepare_owned_resume(self, owner, epoch, outer, server):
        with self._lock:
            if (not self._owned_closed_locked(owner,epoch,outer)
                    or self._owned_stage not in ("paused","prepared","staged","ready")):
                return False
            proof=self._local_proof_locked(server)
            if proof is None:
                return False
            self._owned_listener=proof
            self._owned_stage="prepared"
            return True

    def _same_owned_listener_locked(self, server):
        proof=self._local_proof_locked(server)
        return (proof is not None and self._owned_listener is not None
                and all(a is b for a,b in zip(proof,self._owned_listener)))

    def stage_owned_resume(self, owner, epoch, outer, server):
        with self._lock:
            if (not self._owned_closed_locked(owner,epoch,outer)
                    or self._owned_stage!="prepared" or not self._same_owned_listener_locked(server)):
                return False
            self._owned_stage="staged"
            return True

    def staged_owned_resume_ready(self, owner, epoch, outer, server):
        with self._lock:
            if (not self._owned_closed_locked(owner,epoch,outer)
                    or self._owned_stage not in ("staged","ready") or not self._same_owned_listener_locked(server)):
                return False
            self._owned_stage="ready"
            return True

    def release_owned_resume(self, owner, epoch, outer, server):
        """Only explicit exact post-open release may admit new work."""
        with self._lock:
            if not self._matches_owned(owner,epoch,outer):
                return False
            if not outer.is_set():
                return False
            if (self._owned_stage!="ready" or self._unknown
                    or not self._same_owned_listener_locked(server)):
                self._unknown.add("owned-release-unknown")
                return False
            self._epoch=self._owned_owner=self._owned_outer=None
            self._owned_stage=self._owned_listener=None
            return True

    def owned_context_unknown_after_open(self, owner, epoch, outer):
        with self._lock:
            if self._matches_owned(owner,epoch,outer) and outer.is_set():
                self._unknown.add("owned-context-unknown")

    def closing(self):
        with self._lock:
            return self._epoch is not None

    def has_owner(self, kind):
        with self._lock:
            return kind in self._owners.values()


def _web_control(admission, refusal=None):
    """Own synchronous control operations and allow nested admitted work."""
    def decorate(fn):
        @wraps(fn)
        def wrapper(self, *args, **kwargs):
            _test_scope.deny_unverified_external_operation()
            gate = admission(self)
            ticket = gate.reserve(fn.__name__, inherit=True)
            if ticket is None:
                if refusal is False:
                    return False
                raise RuntimeError("Веб-версия приостановлена для завершения программы")
            return gate._run(ticket, lambda: fn(self, *args, **kwargs))
        return wrapper
    return decorate


class _OwnedHTTPServer(ThreadingHTTPServer):
    """Own the whole connection, before any request-body/auth/DB handling."""
    def __init__(self, address, handler, admission, listener_ticket):
        self._admission = admission
        self._listener_ticket = listener_ticket
        self._serve_loop_active = False
        super().__init__(address, handler)

    def service_actions(self):
        # BaseServer only calls this from a running serve_forever loop. A
        # listener that merely bound a socket or is retrying cannot qualify.
        super().service_actions()
        if self._serve_loop_active:
            self._admission.listener_heartbeat(self._listener_ticket, self)

    def serve_forever(self, poll_interval=0.5):
        self._serve_loop_active = True
        try:
            return super().serve_forever(poll_interval=poll_interval)
        finally:
            # Exemption ends before WebServer's outer server_close().
            self._serve_loop_active = False
            self._admission.listener_left_loop(self._listener_ticket, self)

    def process_request(self, request, client_address):
        # The listener itself is an owner, not authority to admit fresh clients
        # while frozen. No handler or DB access occurs on refusal.
        started = self._admission.start_thread(
            "connection", lambda: self.process_request_thread(request, client_address),
            "Веб-версия: запрос", inherit=False)
        if not started:
            self.shutdown_request(request)


# ====================================================================== туннель
class Tunnel:
    """Туннель Cloudflare (quick tunnel): адрес https://….trycloudflare.com к веб-серверу программы.

    При обновлении и перезапуске программы туннель не закрывается: новая копия программы подхватывает уже работающий
    cloudflared (сведения о нём — в cloudflared.json рабочей папки), поэтому адрес для телефона сохраняется. Новый адрес
    появляется только после перезагрузки компьютера, сбоя туннеля или выключения веб-версии."""

    def __init__(self, server):
        _test_scope.deny_unverified_external_operation()
        self.server = server
        self.proc = None
        self.pid = 0
        self.url = ""
        self.error = ""
        self._stop = threading.Event()
        self._thread = None
        self._watch = None

    @staticmethod
    def exe_path():
        _test_scope.deny_unverified_external_operation()
        from .paths import app_dir
        path = app_dir() / ("cloudflared.exe" if sys.platform == "win32" else "cloudflared")
        _deny_reserved_path(path)
        return path

    @staticmethod
    def _state_file():
        _test_scope.deny_unverified_external_operation()
        from .paths import app_dir
        path = app_dir() / "cloudflared.json"
        _deny_reserved_path(path)
        return path

    def _load_state(self):
        _test_scope.deny_unverified_external_operation()
        try:
            return json.loads(self._state_file().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save_state(self):
        _test_scope.deny_unverified_external_operation()
        try:
            self._state_file().write_text(json.dumps({"pid": self.pid, "url": self.url, "port": self.server.port}),
                                          encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _alive(pid):
        """Процесс pid — работающий cloudflared."""
        _test_scope.deny_unverified_external_operation()
        if not pid:
            return False
        try:
            import psutil
            p = psutil.Process(int(pid))
            return (p.is_running() and p.status() != psutil.STATUS_ZOMBIE
                    and "cloudflared" in (p.name() or "").lower()
                    and not _reserved_test_path(p.exe()))
        except Exception:  # noqa
            return False

    @staticmethod
    def _terminate(pid):
        _test_scope.deny_unverified_external_operation()
        try:
            import psutil
            p = psutil.Process(int(pid))
            if "cloudflared" in (p.name() or "").lower() and not _reserved_test_path(p.exe()):
                p.terminate()
                try:
                    p.wait(5)
                except Exception:  # noqa
                    p.kill()
        except Exception:  # noqa
            pass

    def _exe(self):
        _test_scope.deny_unverified_external_operation()
        import shutil
        path = self.exe_path()
        if path.exists() and path.stat().st_size > 1_000_000:
            return path
        if sys.platform != "win32":
            found = shutil.which("cloudflared")
            if found:
                _deny_reserved_path(found)
                return Path(found)
            raise RuntimeError("cloudflared не установлен")
        import requests
        log("скачивание cloudflared")
        self.error = "скачивается cloudflared для доступа из интернета…"
        tmp = path.with_suffix(".part")
        with requests.get(CLOUDFLARED_URL, stream=True, timeout=60) as r:
            if r.status_code != 200:
                raise RuntimeError(f"не удалось скачать cloudflared: ответ {r.status_code}")
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    if self._stop.is_set():
                        raise RuntimeError("остановлено")
                    f.write(chunk)
        tmp.replace(path)
        return path

    @_web_control(lambda self: self.server._admission)
    def start(self):
        _test_scope.deny_unverified_external_operation()
        if self._thread is not None and self._thread.is_alive():
            return
        # Legacy tunnel discovery/adoption, Popen and watchdog have no proven
        # retirement/transfer protocol. Do not infer completion from stop().
        self.server._admission.unknown("legacy-tunnel")
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, daemon=True, name="Веб-версия: туннель")
        self._thread.start()
        if self._watch is None or not self._watch.is_alive():
            self._watch = threading.Thread(target=self._watchdog, daemon=True, name="Веб-версия: проверка адреса")
            self._watch.start()

    # ------------------------------------------------ проверка адреса
    @staticmethod
    def _resolve(host, timeout=10):
        """IP-адреса имени: сначала через DNS-over-HTTPS Cloudflare (1.1.1.1, без местного DNS — он на некоторых
        компьютерах не видит свежие адреса trycloudflare.com), затем обычным способом."""
        _test_scope.deny_unverified_external_operation()
        ips = []
        try:
            import requests
            r = requests.get("https://1.1.1.1/dns-query", params={"name": host, "type": "A"},
                             headers={"accept": "application/dns-json"}, timeout=timeout)
            ips = [a["data"] for a in (r.json().get("Answer") or []) if a.get("type") == 1]
        except Exception:  # noqa
            pass
        if not ips:
            try:
                import socket
                ips = sorted({ai[4][0] for ai in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)})
            except Exception:  # noqa
                pass
        return ips

    @classmethod
    def _probe(cls, url, timeout=20):
        """Проверка адреса через Cloudflare, как с телефона. True — открывается; False — Cloudflare ответил, что
        туннеля нет (ошибка 530/1033 и т. п.); None — проверить не удалось (нет DNS или связи у компьютера), это не
        повод перезапускать туннель."""
        _test_scope.deny_unverified_external_operation()
        import socket
        import ssl
        host = urlparse(url).hostname or ""
        ips = cls._resolve(host)
        if not ips:
            return None
        try:
            import certifi
            ctx = ssl.create_default_context(cafile=certifi.where())
        except Exception:  # noqa
            ctx = ssl.create_default_context()
        for ip in ips[:3]:
            try:
                with socket.create_connection((ip, 443), timeout) as raw:
                    with ctx.wrap_socket(raw, server_hostname=host) as s:
                        s.settimeout(timeout)
                        s.sendall(f"GET /ping HTTP/1.1\r\nHost: {host}\r\nUser-Agent: CourtMonitor\r\n"
                                  f"Connection: close\r\n\r\n".encode("ascii"))
                        data = b""
                        while len(data) < 8192:
                            chunk = s.recv(4096)
                            if not chunk:
                                break
                            data += chunk
            except Exception:  # noqa
                continue
            head, _, body = data.partition(b"\r\n\r\n")
            m = re.match(rb"HTTP/1\.[01] (\d{3})", head)
            if not m:
                continue
            code = int(m.group(1))
            if code == 200 and b"ok" in body:
                return True
            return False
        return None

    @staticmethod
    def _internet(timeout=15):
        """Есть ли у компьютера связь с Cloudflare вообще (без неё перезапуск туннеля бесполезен)."""
        _test_scope.deny_unverified_external_operation()
        try:
            import requests
            return requests.get("https://www.cloudflare.com/cdn-cgi/trace", timeout=timeout).status_code == 200
        except Exception:  # noqa
            return False

    @_web_control(lambda self: self.server._admission, refusal=False)
    def restart(self, reason=""):
        """Закрыть текущий cloudflared: цикл _run запустит новый и получит новый адрес (постоянный адрес и Telegram
        обновятся сами)."""
        _test_scope.deny_unverified_external_operation()
        log(f"перезапуск туннеля{': ' + reason if reason else ''}")
        p, pid = self.proc, self.pid
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except Exception:  # noqa
                pass
        elif pid:
            self._terminate(pid)

    def _watchdog(self):
        """Каждые WATCH_EVERY секунд проверяет, открывается ли адрес туннеля из интернета. После WATCH_FAILS неудач
        подряд (при работающем интернете) туннель перезапускается — «мёртвый» адрес trycloudflare.com не остаётся
        висеть неделями."""
        _test_scope.deny_unverified_external_operation()
        fails = 0
        if self._stop.wait(WATCH_FIRST):
            return
        while not self._stop.is_set():
            url = self.url
            if url:
                res = self._probe(url)
                if res is True or res is None:
                    fails = 0 if res else fails
                elif self._internet():
                    fails += 1
                    log(f"адрес туннеля не отвечает ({fails}/{WATCH_FAILS}): {url}")
                    if fails >= WATCH_FAILS:
                        if self.restart("адрес не открывается из интернета") is not False:
                            fails = 0
                            self.error = "адрес не отвечал — туннель перезапущен, получаю новый адрес…"
                        else:
                            # Freeze is temporary; don't retire a pending
                            # watchdog decision as if restart had occurred.
                            fails = WATCH_FAILS
            if self._stop.wait(WATCH_EVERY):
                return

    @_web_control(lambda self: self.server._admission)
    def stop(self, keep=False):
        """keep — оставить cloudflared работать (передача работы новой копии программы при обновлении)."""
        _test_scope.deny_unverified_external_operation()
        self._stop.set()
        p, self.proc = self.proc, None
        pid, self.pid = self.pid, 0
        if not keep:
            if p is not None and p.poll() is None:
                try:
                    p.terminate()
                    p.wait(5)
                except Exception:  # noqa
                    try:
                        p.kill()
                    except Exception:  # noqa
                        pass
            elif pid:
                self._terminate(pid)
        self.url = ""

    def _adopt(self):
        """Подхватить туннель, оставленный прежней копией программы. Возвращает True, пока он работает."""
        _test_scope.deny_unverified_external_operation()
        st = self._load_state()
        pid, url = st.get("pid"), st.get("url") or ""
        if not (pid and url and st.get("port") == self.server.port and self._alive(pid)):
            if pid and self._alive(pid):
                self._terminate(pid)              # туннель к другому порту или без адреса — закрыть
            return False
        self.pid, self.url, self.error = int(pid), url, ""
        log(f"туннель прежней копии программы подхвачен: {url}")
        self.server.announce(url, quiet=True)
        while not self._stop.is_set() and self._alive(self.pid):
            self._stop.wait(10)
        if not self._stop.is_set():
            self.url, self.pid = "", 0
        return True

    def _run(self):
        _test_scope.deny_unverified_external_operation()
        backoff = 15
        try:
            self._adopt()
        except Exception as ex:  # noqa
            log(f"туннель: {ex}")
        while not self._stop.is_set():
            try:
                exe = self._exe()
                kw = {}
                if sys.platform == "win32":
                    # без чёрного окна; отдельная группа процессов — туннель переживает перезапуск программы
                    kw["creationflags"] = 0x08000000 | 0x00000200
                else:
                    kw["start_new_session"] = True
                # вывод — в файл, а не в канал: туннель продолжает работать и после завершения этой копии программы
                logf = self._state_file().with_name("cloudflared.log")
                with open(logf, "wb") as out:
                    self.proc = subprocess.Popen(
                        [str(exe), "tunnel", "--no-autoupdate", "--protocol", "http2",
                         "--url", f"http://127.0.0.1:{self.server.port}"],
                        stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
                self.pid = self.proc.pid
                self.error = "туннель запускается…"
                pos = 0
                while self.proc is not None and self.proc.poll() is None:
                    if self._stop.wait(1):
                        return                    # остановка: процесс закрыт (или оставлен) в stop()
                    try:
                        with open(logf, "rb") as f:
                            f.seek(pos)
                            chunk = f.read()
                    except OSError:
                        continue
                    pos += len(chunk)
                    m = TUNNEL_RE.search(chunk.decode("utf-8", "replace"))
                    if m and m.group(0) != self.url:
                        self.url = m.group(0)
                        self.error = ""
                        backoff = 15
                        self._save_state()
                        self.server.announce(self.url)
                if self.proc is not None:
                    self.proc.wait()
                self.url = ""
                if not self._stop.is_set():
                    self.error = "туннель остановился — перезапуск"
            except Exception as ex:  # noqa
                self.error = str(ex)
                log(f"туннель: {ex}")
            if self._stop.wait(backoff):
                break
            backoff = min(600, backoff * 2)


# ====================================================================== сервер
class WebServer:
    """Веб-сервер программы. svc — служба программы (проверки дел запускаются через неё)."""

    def __init__(self, svc=None):
        _test_scope.deny_unverified_external_operation()
        self.svc = svc
        self.httpd = None
        self.port = 0
        self.error = ""
        self._admission = _WebAdmission()
        self.tunnel = Tunnel(self)
        self._fails = []
        self._lock = threading.Lock()
        self._gen = 0

    # ---------------------------------------------------------------- управление
    def begin_web_exit_admission(self):
        """Freeze only admissions; leave existing work and listener untouched."""
        return self._admission.freeze()

    def web_exit_admission_drained(self, epoch):
        """Scoped proof, not global shutdown; active/unknown listener blocks."""
        if not self._admission.drained(epoch):
            return False
        # With an exact frozen epoch and no owners, no new tracked operation
        # can mutate lifecycle state. Unresolved old references fail closed.
        with self._lock:
            if self.httpd is not None:
                return False
        if (self.tunnel.proc is not None or self.tunnel.pid
                or self.tunnel._thread is not None or self.tunnel._watch is not None):
            return False
        return self._admission.drained(epoch)

    def web_exit_local_quiescent(self, epoch):
        """Read-only local readiness, NOT terminal stop/permission to exit.

        A proven serving local listener can remain open while the admission
        gate refuses new connections. The tunnel's independent lifetime still
        requires real ownership/termination or handover evidence elsewhere.
        """
        if (self.tunnel.proc is not None or self.tunnel.pid
                or self.tunnel._thread is not None or self.tunnel._watch is not None):
            return False
        with self._lock:
            server = self.httpd
        return self._admission.local_quiescent(epoch, server)

    def cancel_web_exit_admission(self, epoch):
        return self._admission.cancel(epoch)

    def _owned_web_tunnel_absent(self):
        return (self.tunnel.proc is None and not self.tunnel.pid
                and self.tunnel._thread is None and self.tunnel._watch is None)

    def claim_owned_web_exit(self, owner, outer):
        """No owned Web attempt over an active or unresolved tunnel."""
        with self._lock:
            if not self._owned_web_tunnel_absent():
                return None
            return self._admission.claim_owned(owner,outer)

    def _owned_web_phase(self, method, owner, epoch, outer):
        # The gate's actual listener/owner proof is checked under its own
        # lock. No independent tunnel detachment or terminal claim is made.
        with self._lock:
            if not self._owned_web_tunnel_absent():
                self._admission.owned_context_unknown_after_open(owner,epoch,outer)
                return False
            return method(owner,epoch,outer,self.httpd)

    def owned_web_exit_local_quiescent(self, owner, epoch, outer):
        return self._owned_web_phase(self._admission.owned_local_quiescent,owner,epoch,outer)

    def prepare_owned_web_resume(self, owner, epoch, outer):
        return self._owned_web_phase(self._admission.prepare_owned_resume,owner,epoch,outer)

    def stage_owned_web_resume(self, owner, epoch, outer):
        return self._owned_web_phase(self._admission.stage_owned_resume,owner,epoch,outer)

    def staged_owned_web_resume_ready(self, owner, epoch, outer):
        return self._owned_web_phase(self._admission.staged_owned_resume_ready,owner,epoch,outer)

    def release_owned_web_resume(self, owner, epoch, outer):
        return self._owned_web_phase(self._admission.release_owned_resume,owner,epoch,outer)

    @_web_control(lambda self: self._admission)
    def status(self):
        _test_scope.deny_unverified_external_operation()
        stable = ""
        try:
            stable = _db().get_setting("web_stable_url", "")
        except Exception:  # noqa
            pass
        return {"running": self.httpd is not None, "port": self.port,
                "local": f"http://localhost:{self.port}" if self.httpd is not None else "",
                "url": self.tunnel.url, "stable": stable, "error": self.error or self.tunnel.error}

    @_web_control(lambda self: self._admission)
    def apply(self, db=None):
        """Запустить, перезапустить или остановить веб-версию по текущим настройкам."""
        _test_scope.deny_unverified_external_operation()
        db = db or _db()
        c = cfg(db)
        want = c["enabled"] and bool(c["password"].strip()) and c["tunnel"]
        self.stop(keep_tunnel=want)          # работающий туннель подхватывается снова — адрес не меняется
        if c["enabled"] and c["password"].strip():
            self.start(c)
            if c["tunnel"]:
                self.tunnel.start()
        elif c["enabled"]:
            self.error = "не задан пароль для входа"
        return self.status()

    @_web_control(lambda self: self._admission)
    def start(self, c):
        """Запуск в фоне. Пока порт занят (например, новая копия программы запущена, а прежняя ещё работает),
        попытки повторяются каждые 5 секунд."""
        _test_scope.deny_unverified_external_operation()
        with self._lock:
            self._gen += 1
            gen = self._gen
        self.port = c["port"]
        host = "0.0.0.0" if (c["lan"] or not c["tunnel"]) else "127.0.0.1"

        def work():
            listener_ticket = self._admission.current_listener_ticket()
            if listener_ticket is None:
                self._admission.unknown("listener-identity")
                return
            for attempt in range(120):
                if gen != self._gen:
                    return
                try:
                    httpd = _OwnedHTTPServer((host, self.port), _handler(self),
                                             self._admission, listener_ticket)
                    httpd.daemon_threads = True
                except OSError as ex:
                    self.error = f"порт {self.port} занят ({ex.strerror or ex}); повтор через 5 с"
                    time.sleep(5)
                    continue
                with self._lock:
                    if gen != self._gen:
                        httpd.server_close()
                        return
                    self.httpd = httpd
                self.error = ""
                log(f"веб-сервер запущен: {host}:{self.port}")
                try:
                    httpd.serve_forever(poll_interval=0.5)
                finally:
                    httpd.server_close()
                return
        if not self._admission.start_thread("listener", work, "Веб-версия"):
            raise RuntimeError("Веб-версия приостановлена для завершения программы")

    @_web_control(lambda self: self._admission)
    def stop(self, keep_tunnel=False):
        _test_scope.deny_unverified_external_operation()
        with self._lock:
            self._gen += 1
            httpd, self.httpd = self.httpd, None
        self.tunnel.stop(keep=keep_tunnel)
        if httpd is not None:
            try:
                httpd.shutdown()
            except Exception:  # noqa
                pass
        self.error = ""

    def announce(self, url, quiet=False):
        """Адрес туннеля: в общие настройки (его видит бот на любом из компьютеров) и в обработчик постоянного адреса
        (Cloudflare Workers). Владельцу в Telegram сообщается, только если постоянного адреса нет — иначе адрес для
        телефона не меняется."""
        _test_scope.deny_unverified_external_operation()
        log(f"адрес туннеля: {url}")
        try:
            db = _db()
            if db.get_setting("cf_token", "") and db.get_setting("cf_target", "") != url:
                from . import cfworker
                try:
                    if cfworker.update_target(db, url):
                        db.set_setting("cf_target", url)
                        log(f"постоянный адрес {cfworker.stable_url(db)} направлен на {url}")
                        self.error = ""
                except Exception as ex:  # noqa
                    self.error = f"постоянный адрес не обновлён: {ex}"
                    log(self.error)
            self._pages(db, url)
            if db.get_setting("web_url", "") == url:
                return
            db.set_setting("web_url", url)
            db.set_setting("web_url_at", datetime.now().strftime("%Y-%m-%d %H:%M"))
            stable = db.get_setting("web_stable_url", "")
            # не чаще раза в 6 часов: актуальный адрес всегда выдаёт команда бота /web
            last = db.get_setting("web_url_told", "")
            recent = False
            try:
                recent = bool(last) and datetime.now() - datetime.strptime(last, "%Y-%m-%d %H:%M") < timedelta(hours=6)
            except ValueError:
                pass
            if not quiet and not stable and not recent and db.get_setting("tg_token", ""):
                db.set_setting("web_url_told", datetime.now().strftime("%Y-%m-%d %H:%M"))
                self.tell_owner(db, "🌐 <b>Мониторинг судебных дел — веб-версия</b>\n"
                                    f"Адрес для телефона: {url}\n"
                                    "Адрес меняется при перезапуске туннеля; чтобы он не менялся, задайте постоянный "
                                    "адрес (Настройки → «Веб-версия для телефона»). Актуальный адрес — по команде /web.")
        except Exception as ex:  # noqa
            log(f"сообщение об адресе: {ex}")

    def _pages(self, db, url):
        """Постоянный адрес на GitHub Pages: текущий адрес туннеля — в gist, страница создаётся при первом запуске."""
        _test_scope.deny_unverified_external_operation()
        from . import ghpages
        if not ghpages.token(db):
            old = ghpages.pages_url(db)
            if old or db.get_setting("web_pages_token", "") or db.get_setting("web_gist", ""):
                db.set_setting("web_pages_error", ghpages.PAGES_TOKEN_ERROR)
                # Retain canonical Pages URL, Gist and target; stop advertising a stale derived redirect.
                if old and db.get_setting("web_stable_url", "") == old and db.get_setting("web_pages_target", "") != url:
                    db.set_setting("web_stable_url", "")
            return
        try:
            if db.get_setting("web_pages_target", "") != url and ghpages.update_target(db, url):
                db.set_setting("web_pages_target", url)
                log(f"адрес для страницы GitHub Pages обновлён: {url}")
            if not ghpages.pages_url(db):
                purl = ghpages.setup(db)
                log(f"постоянный адрес создан: {purl}")
                if not db.get_setting("web_stable_url", ""):
                    db.set_setting("web_stable_url", purl)
                if db.get_setting("tg_token", ""):
                    self.tell_owner(db, "🌐 <b>Веб-версия: постоянный адрес</b>\n" + purl + "\n\nНа iPhone: откройте "
                                    "ссылку в Safari → «Поделиться» → «На экран „Домой“». Адрес больше не меняется; "
                                    "первые 1-2 минуты страница может ещё не открываться.")
            # Recover the derived stable URL after explicit credentials successfully retarget the existing page.
            purl = ghpages.pages_url(db)
            if purl and db.get_setting("web_pages_target", "") == url:
                if not db.get_setting("web_stable_url", ""):
                    db.set_setting("web_stable_url", purl)
                db.set_setting("web_pages_error", "")
        except ghpages.PagesError as ex:
            db.set_setting("web_pages_error", str(ex))
            log(f"постоянный адрес (GitHub Pages): {ex}")
        except Exception as ex:  # noqa
            log(f"постоянный адрес (GitHub Pages): {ex}")

    @staticmethod
    def tell_owner(db, text):
        _test_scope.deny_unverified_external_operation()
        from .tg_api import TgApi
        api = TgApi(db.get_setting("tg_token", ""), db.get_setting("tg_proxy", ""), db.get_setting("tg_api_base", ""))
        for u in db.tg_users():
            if u["role"] == "owner":
                try:
                    api.send(u["user_id"], text)
                except Exception:  # noqa
                    pass

    @_web_control(lambda self: self._admission)
    def retarget(self):
        """Повторно направить постоянный адрес на текущий туннель (после настройки или сбоя обновления)."""
        _test_scope.deny_unverified_external_operation()
        if self.tunnel.url:
            db = _db()
            db.set_setting("cf_target", "")
            db.set_setting("web_url", "")
            self.announce(self.tunnel.url, quiet=True)

    # ---------------------------------------------------------------- вход
    def check_login(self, db, password, now=None):
        _test_scope.deny_unverified_external_operation()
        now = now or time.time()
        self._fails = [t for t in self._fails if now - t < 600]
        if len(self._fails) >= 8:
            return None, "Слишком много попыток. Подождите 10 минут."
        pw = cfg(db)["password"]
        if not pw or not hmac.compare_digest(str(password or "").encode("utf-8"), pw.encode("utf-8")):
            self._fails.append(now)
            return None, "Неверный пароль"
        return token(db), None

    def authed(self, db, cookie_header):
        _test_scope.deny_unverified_external_operation()
        c = SimpleCookie()
        try:
            c.load(cookie_header or "")
        except Exception:  # noqa
            return False
        tok = c[COOKIE].value if COOKIE in c else ""
        return bool(tok) and bool(cfg(db)["password"]) and hmac.compare_digest(tok, token(db))

    # ---------------------------------------------------------------- проверка дел
    @_web_control(lambda self: self._admission, refusal=False)
    def run_check(self, ids, source="веб-версия"):
        """Запуск проверки через службу программы (в основном потоке); без службы — в фоне здесь."""
        _test_scope.deny_unverified_external_operation()
        svc = self.svc
        if self._admission.has_owner("service-check-transfer"):
            raise ValueError(_WEB_TRANSFER_UNCERTAIN)
        queue = getattr(svc, "queue_web_check", None)
        if callable(queue):
            if self.check_running():
                return False
            # The opaque owner is registered before calling Service; no
            # Web lock is held during the cross-thread reservation. Service
            # must first own exactly this ticket in its pending/active map.
            # Identity is the ACK; emit(), a bool or an equal value is not.
            payload = tuple(ids)
            ticket = self._admission.reserve("service-check-transfer", inherit=True, unique=True)
            if ticket is None:
                raise ValueError(_WEB_TRANSFER_UNCERTAIN)
            try:
                ack = queue(ticket, payload, source)
            except Exception:
                # The other side may already have reserved or dispatched it.
                # Retain exactly one unknown owner, never retry or expose it.
                raise ValueError(_WEB_TRANSFER_UNCERTAIN) from None
            if ack is ticket:
                self._admission._release(ticket)
                return True
            if ack is False:  # explicit pre-reservation/pre-emit refusal ONLY
                self._admission._release(ticket)
                return False
            raise ValueError(_WEB_TRANSFER_UNCERTAIN)

        if svc is not None and hasattr(svc, "web_check"):
            if self.check_running():
                return False
            # Preserve the old signal outside a freeze, but never confuse it
            # with acknowledged ownership or fall back after an ACK attempt.
            dispatch = self._admission.reserve("legacy-service-dispatch", inherit=False)
            if dispatch is None:
                return False
            try:
                self._admission.unknown("legacy-service-check")
                svc.web_check.emit(list(ids), source)
                return True
            except Exception:
                raise ValueError(_WEB_TRANSFER_UNCERTAIN) from None
            finally:
                self._admission._release(dispatch)

        def work():
            from . import bot as botmod
            try:
                botmod.run_checks(ids, workers=3)
            except Exception as ex:  # noqa
                log(f"проверка: {ex}")
        return self._admission.start_thread("check", work, "Веб-версия: проверка")

    def check_running(self):
        """Идёт проверка дел или разбор её результатов (папки дел, «Входящие», индекс): новая проверка сейчас не
        начнётся. Публичный Service.busy() (W5-A); без него (прежняя служба, проверки) - прежний признак."""
        _test_scope.deny_unverified_external_operation()
        svc = self.svc
        if svc is not None and callable(getattr(svc, "busy", None)):
            return bool(svc.busy())
        return bool(getattr(svc, "_running_check", False))

    def check_refusal(self):
        """Почему проверка не запущена - текст службы (Service.check_refusal_text) или прежний."""
        _test_scope.deny_unverified_external_operation()
        if self._admission.closing():
            return "Веб-версия приостановлена для завершения программы"
        if callable(getattr(self.svc, "queue_web_check", None)):
            return "Проверка не принята службой. Повторите после завершения текущей работы."
        fn = getattr(self.svc, "check_refusal_text", None)
        if callable(fn):
            try:
                return fn()
            except Exception:  # noqa - текст ответа не должен ронять запрос
                pass
        return "уже идёт проверка дел — повторите через несколько минут"


# ====================================================================== обработчик запросов
def _handler(server):
    _test_scope.deny_unverified_external_operation()
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "CourtMonitor"

        def log_message(self, *a):          # без журнала каждого запроса
            pass

        # ------------------------------------------------ ответы
        def _send(self, code, body, ctype, headers=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, code, obj, headers=None):
            self._send(code, json.dumps(obj, ensure_ascii=False, default=str), "application/json; charset=utf-8", headers)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise ValueError("слишком большой запрос")
            raw = self.rfile.read(n) if n else b""
            try:
                return json.loads(raw.decode("utf-8")) if raw else {}
            except ValueError:
                return {}

        def _secure(self):
            return (self.headers.get("X-Forwarded-Proto") or "").lower() == "https"

        # ------------------------------------------------ GET
        def do_GET(self):
            _test_scope.deny_unverified_external_operation()
            u = urlparse(self.path)
            p = u.path
            if p in ("/", "/index.html"):
                from .web_ui import PAGE
                from . import __version__
                from .author import BRAND_TITLE
                return self._send(200, PAGE.replace("{{VERSION}}", __version__).replace("{{CREDIT}}", BRAND_TITLE),
                                  "text/html; charset=utf-8")
            if p == "/ping":
                return self._send(200, "ok", "text/plain; charset=utf-8")
            if p == "/manifest.json":
                return self._json(200, {"name": "Мониторинг судебных дел", "short_name": "Суды", "start_url": "/",
                                        "display": "standalone", "background_color": "#f4f6fa", "theme_color": "#39404B",
                                        "icons": [{"src": "/icon.png", "sizes": "180x180", "type": "image/png"}]})
            if p in ("/icon.png", "/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.ico"):
                from .web_icon import png
                return self._send(200, png(), "image/png", {"Cache-Control": "max-age=86400"})
            db = _db()
            if not server.authed(db, self.headers.get("Cookie")):
                return self._send(401, "Требуется вход", "text/plain; charset=utf-8")
            q = parse_qs(u.query)
            if p == "/file":
                return self._file(db, (q.get("p") or [""])[0], (q.get("dl") or [""])[0] == "1")
            if p == "/act":
                try:
                    r = db.conn.execute("SELECT * FROM acts WHERE id = ?", (int((q.get("id") or ["0"])[0]),)).fetchone()
                except ValueError:
                    r = None
                if r is None or not r["saved_path"]:
                    return self._send(404, "Файл акта не сохранён на компьютере", "text/plain; charset=utf-8")
                return self._file(db, r["saved_path"], False)
            if p == "/ics":
                from . import calendar_sync as CAL
                return self._send(200, CAL.ics_bytes(db), "text/calendar; charset=utf-8",
                                  {"Content-Disposition": "attachment; filename*=UTF-8''" + quote("Судебные дела.ics")})
            return self._send(404, "Не найдено", "text/plain; charset=utf-8")

        do_HEAD = do_GET

        def _file(self, db, path, download):
            _test_scope.deny_unverified_external_operation()
            from .mcp_server import _inside_case_folders
            fp = Path(path)
            if not path or not _inside_case_folders(db, fp):
                return self._send(403, "Открыть можно только документы из папок дел", "text/plain; charset=utf-8")
            if not fp.is_file():
                return self._send(404, "Файл не найден", "text/plain; charset=utf-8")
            if fp.stat().st_size > MAX_FILE:
                return self._send(413, "Файл слишком большой для передачи на телефон", "text/plain; charset=utf-8")
            ctype = mimetypes.guess_type(fp.name)[0] or "application/octet-stream"
            if fp.suffix.lower() == ".docx":
                ctype = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            disp = ("attachment" if download else "inline") + "; filename*=UTF-8''" + quote(fp.name)
            return self._send(200, fp.read_bytes(), ctype, {"Content-Disposition": disp})

        # ------------------------------------------------ POST
        def do_POST(self):
            _test_scope.deny_unverified_external_operation()
            p = urlparse(self.path).path
            try:
                data = self._body()
            except ValueError as ex:
                return self._json(413, {"error": str(ex)})
            db = _db()
            if p == "/login":
                tok, err = server.check_login(db, data.get("password"))
                if err:
                    time.sleep(1.0)
                    return self._json(401 if "Неверный" in err else 429, {"error": err})
                log("выполнен вход")
                attrs = "; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax" + ("; Secure" if self._secure() else "")
                return self._json(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}={tok}{attrs}"})
            if p == "/logout":
                return self._json(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})
            if not p.startswith("/api/"):
                return self._json(404, {"error": "не найдено"})
            if not server.authed(db, self.headers.get("Cookie")):
                return self._json(401, {"error": "auth"})
            action = p[5:]
            fn = API.get(action)
            if fn is None:
                return self._json(404, {"error": "неизвестное действие"})
            try:
                return self._json(200, fn(server, db, data or {}))
            except (ValueError, KeyError) as ex:
                return self._json(400, {"error": str(ex).strip("'")})
            except Exception as ex:  # noqa
                import traceback
                log(f"{action}: " + traceback.format_exc())
                return self._json(500, {"error": f"{type(ex).__name__}: {ex}"})
    return H


# ====================================================================== действия
def _session():
    _test_scope.deny_unverified_external_operation()
    from . import assistant as A
    return A.Session(actor=ACTOR)


def _case(db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import _find_case
    return _find_case(db, {"case_id": a.get("id") or a.get("case_id"), "number": a.get("number")})


def _change_kind(row):
    try:
        from .ui_main import change_kind
        return change_kind(row)
    except Exception:  # noqa
        return row["kind"] if "kind" in row.keys() and row["kind"] else "Новое событие"


def _kinds():
    try:
        from .ui_main import JOURNAL_KINDS, JOURNAL_HIDDEN_DEFAULT
        return list(JOURNAL_KINDS), list(JOURNAL_HIDDEN_DEFAULT)
    except Exception:  # noqa
        return [], ["Сбой проверки", "Проверка восстановлена", "Ошибка"]


def a_overview(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from . import __version__
    from . import calc236 as C
    from .mcp_server import t_upcoming
    t = C.totals(db)
    planned = sum(t["planned"].values())
    left = t.get("remaining", 0.0) or 0.0
    cases = db.cases()
    live = [c for c in cases if (c["state"] or "") != "Архив"]
    failed = [c for c in live if c["monitored"] and c["check_status"] in ("error", "partial")]
    last = max((c["last_checked"] or "" for c in cases), default="")
    up = t_upcoming(db, {"days": int(a.get("days") or 14)})
    hidden = set(_kinds()[1])
    rows = db.conn.execute(
        "SELECT changes.*, cases.number, cases.client FROM changes LEFT JOIN cases ON cases.id = changes.case_id "
        "ORDER BY changes.id DESC LIMIT 60").fetchall()
    recent = [{"when": r["detected_at"], "kind": _change_kind(r), "text": r["description"], "case_id": r["case_id"],
               "number": r["number"], "client": r["client"]} for r in rows if _change_kind(r) not in hidden][:12]
    by_case = []
    for cid, v in t["cases"].items():
        if v.get("remaining") or v.get("planned"):
            c = db.case(cid)
            if c is not None:
                by_case.append({"case_id": cid, "number": c["number"], "client": c["client"],
                                "remaining": v.get("remaining") or 0, "planned": v.get("planned") or 0})
    by_case.sort(key=lambda x: -(x["remaining"] + x["planned"]))
    return {"version": __version__, "now": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "money": {"remaining": left, "planned": planned, "remaining_text": C.money(left), "planned_text": C.money(planned),
                      "cases": by_case[:40]},
            "cases_total": len(cases), "cases_live": len(live), "failed": len(failed), "last_checked": last,
            "checking": server.check_running(), "hearings": up["hearings"], "deadlines": up["deadlines"],
            "recent": recent, "mos_lk_last": db.get_setting("mos_lk_last", ""), "gas_last": db.get_setting("gas_last", "")}


def a_cases(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .constants import CASE_STATES
    from .mcp_server import t_list_cases
    r = t_list_cases(db, {"query": a.get("query") or "", "state": a.get("state") or "active", "group": a.get("group") or "",
                          "limit": int(a.get("limit") or 500)})
    extra = {c["id"]: c for c in db.cases()}
    for x in r["cases"]:
        c = extra.get(x["case_id"])
        if c is not None:
            x["check_status"] = c["check_status"]
            x["monitored"] = bool(c["monitored"])
    r["groups"] = [g["name"] for g in db.case_groups()]
    r["states"] = list(CASE_STATES)
    return r


def a_case(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .assistant import EDITABLE
    from .constants import CASE_STATES, CATEGORIES, INSTANCES
    from .mcp_server import t_get_case
    c = _case(db, a)
    d = t_get_case(db, {"case_id": c["id"], "events": int(a.get("events") or 300)})
    d["monitored"] = bool(c["monitored"])
    d["check_status"] = c["check_status"]
    d["editable"] = {k: v for k, v in EDITABLE.items() if k not in ("folder",)}
    d["values"] = {k: c[k] for k in EDITABLE if k in c.keys() and k != "folder"}
    d["states"], d["instances"], d["categories"] = list(CASE_STATES), list(INSTANCES), list(CATEGORIES)
    d["all_groups"] = [g["name"] for g in db.case_groups()]
    d["changes"] = [{"when": r["detected_at"], "kind": _change_kind(r), "text": r["description"]}
                    for r in db.conn.execute("SELECT * FROM changes WHERE case_id = ? ORDER BY id DESC LIMIT 100",
                                             (c["id"],)).fetchall()]
    return d


def a_case_sums(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from . import sums
    return sums.get_sums(db, _case(db, a))


def a_case_parties(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_case_parties
    return t_case_parties(db, {"case_id": _case(db, a)["id"]})


def a_case_files(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_case_files
    c = _case(db, a)
    try:
        r = t_case_files(db, {"case_id": c["id"]})
    except Exception as ex:  # noqa
        return {"folder": "", "files": [], "error": str(ex)}
    skip = ("_ОПИСЬ", "_опись")
    r["files"] = [f for f in r["files"] if not any(s in f["name"] for s in skip)]
    return r


def a_case_brief(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from . import casebrief as CB
    c = _case(db, a)
    p = CB.existing_brief(c)
    if p is None:
        return {"brief": "", "note": "Сводка «Анализ дела» по этому делу ещё не подготовлена."}
    body, _reg = CB.split(p.read_text(encoding="utf-8", errors="replace"))
    return {"brief": body, "file": str(p), "modified": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M")}


def a_case_contacts(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_court_contacts
    return t_court_contacts(db, {"case_id": _case(db, a)["id"]})


def a_read_act(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_read_act
    return t_read_act(db, {"act_id": int(a["act_id"])})


def a_read_file(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_read_file
    return t_read_file(db, {"path": a.get("path") or ""})


def a_changes(server, db, a):
    _test_scope.deny_unverified_external_operation()
    kinds, hidden_default = _kinds()
    hidden = set(a["hidden"]) if isinstance(a.get("hidden"), list) else set(hidden_default)
    days = int(a.get("days") or 7)
    since = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    q = ("SELECT changes.*, cases.number, cases.client, courts.name AS court_name FROM changes "
         "LEFT JOIN cases ON cases.id = changes.case_id LEFT JOIN courts ON courts.id = cases.court_id "
         "WHERE changes.detected_at >= ? ORDER BY changes.detected_at DESC, changes.id DESC LIMIT 2000")
    text = (a.get("query") or "").lower().strip()
    out = []
    for r in db.conn.execute(q, (since,)).fetchall():
        k = _change_kind(r)
        if k in hidden:
            continue
        if text and text not in " ".join(str(r[x] or "") for x in ("description", "number", "client", "court_name")).lower():
            continue
        out.append({"when": r["detected_at"], "kind": k, "text": r["description"], "case_id": r["case_id"],
                    "number": r["number"], "client": r["client"], "court": r["court_name"]})
    return {"kinds": kinds, "hidden_default": hidden_default, "hidden": sorted(hidden), "items": out[:500],
            "total": len(out)}


def a_deadlines(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from . import deadlines as DL
    days = int(a.get("days") or 60)
    return {"items": [{"deadline_id": r["id"], "due_date": r["due_date"], "days_left": DL.days_left(r["due_date"]),
                       "title": r["title"], "case_id": r["case_id"], "number": r["number"], "court": r["court_name"],
                       "client": r["client"], "basis": r["basis"], "note": r["note"],
                       "legal_due": r["legal_due"] if r["legal_due"] != r["due_date"] else None}
                      for r in DL.open_deadlines(db, days)]}


def a_writs(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_writs
    return t_writs(db, {})


def a_plan(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_hearing_plan
    return t_hearing_plan(db, {"days": int(a.get("days") or 14)})


def a_gas(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_list_gas_appeals
    return t_list_gas_appeals(db, {"query": a.get("query") or "", "limit": 300})


def a_moslk(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_list_mos_lk
    return {"docs": t_list_mos_lk(db, {"kind": "docs", "limit": 200}),
            "access": t_list_mos_lk(db, {"kind": "access", "limit": 200}), "last": db.get_setting("mos_lk_last", "")}


def a_stale(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_stale_requests
    r = t_stale_requests(db, {})
    return {"total": r.get("total", len(r.get("items") or [])),
            "items": [{"source": x.get("source"), "number": x.get("number"), "filed": x.get("filed"), "court": x.get("court"),
                       "case_number": x.get("case_number"), "case_id": x.get("case_id"), "status": x.get("status"),
                       "days": x.get("days_in_status"), "problem": x.get("problem"), "template": x.get("template")}
                      for x in r.get("items") or []]}


def a_courts(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_find_court
    return t_find_court(db, {"query": a.get("query") or ""})


def a_court_contacts(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_court_contacts
    return t_court_contacts(db, {"court": a.get("court") or "", "query": a.get("query") or ""})


def a_search_files(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_search_files
    if not (a.get("query") or "").strip():
        raise ValueError("введите текст для поиска")
    args = {"query": a["query"].strip(), "limit": 30, "time_budget": 15}
    if a.get("case_id"):
        args["case_id"] = a["case_id"]
    return t_search_files(db, args)


def a_calc236(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_calc236
    args = {k: a[k] for k in ("amount", "due", "until", "date_from", "date_to") if a.get(k) not in (None, "")}
    for k in ("due", "until", "date_from", "date_to"):
        if args.get(k) and re.match(r"^\d{2}\.\d{2}\.\d{4}$", args[k]):
            args[k] = datetime.strptime(args[k], "%d.%m.%Y").date().isoformat()
    if args.get("amount"):
        from . import calc236 as C
        args["amount"] = C.kop(args["amount"]) / 100
    if args.get("until"):
        args["until"] = datetime.strptime(args["until"], "%Y-%m-%d").date()
    return t_calc236(db, args)


def a_overview_program(server, db, a):
    """Состояние программы — по-русски, со ссылками на дела."""
    _test_scope.deny_unverified_external_operation()
    from . import assistant as A
    o = A.program_overview(db)

    def cases(ids):
        out = []
        for i in ids:
            c = db.case(i)
            if c is not None:
                out.append({"case_id": i, "title": c["client"] or c["number"] or str(i), "note": c["number"] or ""})
        return out
    sec = [{"title": "Сбои проверки", "items": [{"case_id": x["case_id"], "title": x["number"] or str(x["case_id"]),
                                                 "note": x.get("error") or ""} for x in o.get("check_failures") or []]},
           {"title": "Дела без доверителя", "items": cases(o.get("not_archived_without_client") or [])},
           {"title": "Дела без ссылки на сайт суда", "items": cases(o.get("not_archived_without_link_to_site") or [])},
           {"title": "Дела не отслеживаются", "items": cases(o.get("not_archived_not_monitored") or [])}]
    facts = [["Версия программы", o.get("version")], ["Дел всего", o.get("cases_total")]]
    facts += [[f"— {k}", v] for k, v in (o.get("cases_by_state") or {}).items()]
    facts += [["Рассмотрены, но не в архиве", o.get("considered_but_not_archived")],
              ["Просроченные невыполненные сроки", o.get("overdue_open_deadlines")],
              ["Последнее изменение", o.get("last_change_detected")],
              ["Дел с суммами", (o.get("sums") or {}).get("cases_with_sums")],
              ["Групп дел", len(o.get("groups") or [])],
              ["Последнее чтение ГАС «Правосудие»", db.get_setting("gas_last", "")],
              ["Последнее чтение кабинета mos-gorsud.ru", db.get_setting("mos_lk_last", "")]]
    return {"facts": [f for f in facts if f[1] not in (None, "")], "sections": sec}


# ---------------------------------------------------------------- изменения
def a_add_note(server, db, a):
    _test_scope.deny_unverified_external_operation()
    c = _case(db, a)
    text = (a.get("text") or "").strip()
    if not text:
        raise ValueError("пустое примечание")
    stamp = datetime.now().strftime("%d.%m.%Y")
    notes = ((c["notes"] or "").rstrip() + f"\n{stamp}: {text}").strip()
    db.update_case_fields(c["id"], notes=notes)
    db.add_change(c["id"], f"{ACTOR}: добавлено примечание «{text[:200]}»", "Изменено вручную")
    return {"ok": True, "notes": notes}


def a_add_deadline(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from . import deadlines as DL
    c = _case(db, a)
    title = (a.get("title") or "").strip()
    due = DL.parse_date(a.get("due_date") or "")
    if not title or due is None:
        raise ValueError("укажите название срока и дату его окончания (ДД.ММ.ГГГГ)")
    db.conn.execute(
        "INSERT INTO deadlines(case_id, kind, title, base_date, due_date, basis, auto, done, note, created_at) "
        "VALUES (?,?,?,?,?,?,0,0,?,?)",
        (c["id"], "manual", title, "", due.isoformat(), (a.get("basis") or "").strip() or "внесён в веб-версии",
         (a.get("note") or "").strip(), datetime.now().strftime("%Y-%m-%d %H:%M")))
    db.conn.commit()
    db.add_change(c["id"], f"{title}: срок истекает {DL.fmt(due)} (внесён в веб-версии)", "Процессуальный срок")
    return {"ok": True}


def a_deadline_done(server, db, a):
    _test_scope.deny_unverified_external_operation()
    r = db.conn.execute("SELECT * FROM deadlines WHERE id = ?", (int(a["deadline_id"]),)).fetchone()
    if r is None:
        raise ValueError("срок не найден")
    done = 1 if a.get("done", True) else 0
    db.conn.execute("UPDATE deadlines SET done = ? WHERE id = ?", (done, r["id"]))
    db.conn.commit()
    db.add_change(r["case_id"], f"{r['title']}: срок отмечен {'выполненным' if done else 'невыполненным'} (веб-версия)",
                  "Процессуальный срок")
    return {"ok": True, "done": bool(done)}


def a_update_case(server, db, a):
    _test_scope.deny_unverified_external_operation()
    fields = dict(a.get("fields") or {})
    fields.pop("folder", None)          # папку дела можно указать только в окне программы
    c = _case(db, a)
    return _session().update_case(db, {"case_id": c["id"], "fields": fields})


def a_set_groups(server, db, a):
    _test_scope.deny_unverified_external_operation()
    c = _case(db, a)
    return _session().set_groups(db, {"case_id": c["id"], "add": a.get("add") or [], "remove": a.get("remove") or []})


def a_plan_item(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_plan_item
    return t_plan_item(db, {k: a[k] for k in ("item_id", "done", "text", "delete") if k in a})


def a_add_plan_item(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from . import plan as PL
    c = _case(db, a)
    text = (a.get("text") or "").strip()
    if not text:
        raise ValueError("пустой пункт")
    PL.set_plan(db, c["id"], PL.fmt(c["next_hearing"]), [{"kind": a.get("kind") or "Иное", "text": text,
                                                           "due": a.get("due") or ""}], replace=False,
                source=PL.MANUAL)
    db.add_change(c["id"], f"{ACTOR}: в план к заседанию добавлен пункт «{text[:150]}»", "План")
    return {"ok": True}


def a_add_receipt(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from . import calc236 as C
    c = _case(db, a)
    amount = C.kop(a.get("amount"))
    if not amount or amount <= 0:
        raise ValueError("укажите полученную сумму")
    d = a.get("date") or datetime.now().date().isoformat()
    if re.match(r"^\d{2}\.\d{2}\.\d{4}$", d):
        d = datetime.strptime(d, "%d.%m.%Y").date().isoformat()
    C.save_receipt(db, c["id"], {"paid_date": d, "amount_kop": amount, "way": (a.get("way") or "").strip(),
                                 "note": (a.get("note") or "").strip(), "source": "веб"})
    db.add_change(c["id"], f"{ACTOR}: внесено получение {C.rub_kop(amount)} ₽ от {datetime.fromisoformat(d):%d.%m.%Y}",
                  "Суммы")
    return {"ok": True}


def a_delete_receipt(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from . import calc236 as C
    c = _case(db, a)
    rid = int(a["receipt_id"])
    if rid not in {r["id"] for r in C.receipts(db, c["id"])}:
        raise ValueError("получение не относится к этому делу")
    C.delete_receipt(db, rid)
    db.add_change(c["id"], f"{ACTOR}: удалена запись о получении", "Суммы")
    return {"ok": True}


def a_set_writ(server, db, a):
    _test_scope.deny_unverified_external_operation()
    from .mcp_server import t_set_writ
    keys = ("writ_id", "case_id", "kind", "requested", "request_way", "request_ref", "issued", "number_writ",
            "recipient", "sent", "received", "note", "delete")
    args = {k: a[k] for k in keys if k in a}
    if a.get("writ_id") and a.get("number_writ") is not None:
        args["number"] = args.pop("number_writ")
    return t_set_writ(db, args)


def a_check(server, db, a):
    _test_scope.deny_unverified_external_operation()
    if a.get("case_id"):
        c = _case(db, a)
        ids, what = [c["id"]], f"дела {c['number'] or c['id']}"
    else:
        ids = [c["id"] for c in db.cases() if c["monitored"]]
        what = f"дел: {len(ids)}"
    if not ids:
        raise ValueError("нет дел для проверки")
    if not server.run_check(ids):
        raise ValueError(server.check_refusal())
    return {"ok": True, "note": f"Запрос проверки {what} передан на обработку. Результат — в журнале изменений."}


def a_add_case(server, db, a):
    _test_scope.deny_unverified_external_operation()
    url = (a.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        raise ValueError("укажите ссылку на карточку дела на сайте суда (sudrf.ru, mos-gorsud.ru)")
    client, status = (a.get("client") or "").strip(), (a.get("status") or "").strip()

    def work():
        from . import batch
        d = _db()
        try:
            res = batch.add_many(d, [{"url": url, "client": client, "status": status}],
                                 {"status": status, "client": client, "monitored": True})
            text = batch.summary(res)
            cid = res[0][4] if res and res[0] else None
            d.add_change(cid, f"{ACTOR}: добавление дела по ссылке — {text}", "Сведения о деле")
        except Exception as ex:  # noqa
            log(f"добавление дела: {ex}")
            d.add_change(None, f"{ACTOR}: не удалось добавить дело по ссылке {url}: {ex}", "Ошибка")
    if not server._admission.start_thread("add-case", work, "Веб-версия: добавление дела"):
        raise ValueError("Веб-версия приостановлена для завершения программы")
    return {"ok": True, "note": "Дело добавляется: сведения загружаются с сайта суда. Результат — в журнале изменений."}


def a_delete_case(server, db, a):
    _test_scope.deny_unverified_external_operation()
    if not a.get("confirm"):
        raise ValueError("подтвердите удаление")
    c = _case(db, a)
    db.delete_case(c["id"])
    db.add_change(None, f"{ACTOR}: удалено дело {c['number'] or c['id']} ({c['court_name'] or ''}); файлы в папке дела "
                        "не удалены", "Изменено вручную")
    return {"ok": True}


API = {name[2:]: fn for name, fn in globals().items() if name.startswith("a_") and callable(fn)}
