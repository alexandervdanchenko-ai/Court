"""Управление браузером программы по протоколу Chrome DevTools (CDP).

С 0.67.2 основной исполнитель - браузер ego lite (courtmon/ego.py): Chrome(...) возвращает объект ego с тем же
интерфейсом. Отдельное окно Google Chrome (ChromeWindow ниже) осталось запасным путём: оно используется, если
в настройках выбрано «Окно Chrome программы» или ego lite на компьютере не установлен.

Окно Chrome: программа запускает Chrome с собственным профилем (ваш обычный профиль Chrome не затрагивается) и
порт отладки, доступный только с этого компьютера (127.0.0.1). Основной профиль Chrome для этого использовать
нельзя: начиная с версии 136 Chrome не допускает управление основным профилем (ключ --remote-debugging-port
игнорируется), а его файлы cookie и пароли зашифрованы ключом, привязанным к этому профилю. Профиль программы
постоянный: вход и файлы cookie сохраняются между запусками.
"""
import contextlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import quote, urlparse

from .lazynet import requests   # requests - при первом сетевом обращении (W6-A, backlog №8)

DEFAULT_PORT = 9223
PILOT_PORT = 19444
# In-memory ownership only: never attach to a previous process or another app.
_pilot_process = None
_pilot_exit_registered = False


def _pilot():
    from . import pilot_courts as PC
    return PC.enabled()


def _pilot_dir(name, *, create=False):
    import stat
    from .paths import app_dir
    base = app_dir()
    p = base / name
    if p.resolve() != p.absolute():
        raise CdpError("Local pilot browser path alias refused.")
    for q in (p, *p.parents):
        try:
            st = q.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            raise CdpError("Local pilot browser path alias refused.")
    if create:
        p.mkdir(exist_ok=True)
    return p


def _pilot_url(url):
    """The public court adapter owns the allowed route list, not CDP callers."""
    if url == "about:blank":
        return url
    if not isinstance(url, str) or any(ord(ch) < 33 for ch in url) or "\\" in url:
        raise CdpError("Invalid local pilot browser URL.")
    from . import pilot_courts as PC
    from .build_config import DEFAULT_SERVER
    try:
        p = urlparse(url)
    except ValueError as ex:
        raise CdpError("Invalid local pilot browser URL.") from ex
    if (p.scheme, p.netloc) == ("https", "127.0.0.1:18443") and DEFAULT_SERVER == "https://127.0.0.1:18443":
        # Synthetic local issuer only; no ordinary browser or certificate override.
        if p.username is None and p.password is None and not p.fragment:
            return url
    try:
        return PC.public_url(url)
    except (AttributeError, ValueError, PC.PilotError) as ex:
        raise CdpError("Local pilot browser permits only public court routes.") from ex


def _pilot_ws(url):
    p = urlparse(url)
    if (p.scheme != "ws" or p.netloc != f"127.0.0.1:{PILOT_PORT}" or p.query or p.fragment
            or not re.fullmatch(r"/devtools/(?:browser|page)/[A-Za-z0-9-]+", p.path)):
        raise CdpError("Local pilot refused foreign DevTools endpoint.")
    return url


def _pilot_owner(*, listener=True):
    """Verify the actual child and its listener; no process enumeration or attaching."""
    if _pilot_process is None:
        return False
    proc, started, exe, profile = _pilot_process
    try:
        import psutil
        if proc.poll() is not None:
            return False
        p = psutil.Process(proc.pid)
        if p.create_time() != started or os.path.normcase(p.exe()) != os.path.normcase(exe):
            return False
        cmd = p.cmdline()
        if f"--remote-debugging-port={PILOT_PORT}" not in cmd:
            return False
        profiles = [a.split("=", 1)[1] for a in cmd if a.startswith("--user-data-dir=")]
        if len(profiles) != 1 or os.path.normcase(os.path.abspath(profiles[0].strip('"'))) != os.path.normcase(str(profile)):
            return False
        if profile != _pilot_dir("PublicCourtBrowser"):
            return False
        if not listener:
            return True
        addr = [(c.laddr.ip, c.laddr.port) for c in p.net_connections(kind="tcp")
                if c.status == psutil.CONN_LISTEN and c.laddr.port == PILOT_PORT]
        return ("127.0.0.1", PILOT_PORT) in addr and all(ip in ("127.0.0.1", "::1") for ip, _ in addr)
    except Exception:
        return False


def _pilot_require_owner():
    if not _pilot_owner():
        raise CdpError("Local pilot cannot prove ownership of its dedicated browser.")


def _pilot_exit_cleanup():
    # Normal application shutdown; active handoffs/foreign tabs still win.
    try:
        close_idle(idle_s=0)
    except Exception:
        pass


def _pilot_port_free():
    import socket
    with socket.socket() as test:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            test.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            test.bind(("127.0.0.1", PILOT_PORT))
        except OSError as ex:
            raise CdpError("Local pilot browser port already in use; no attachment attempted.") from ex


def _http(win, verb, path, timeout):
    if not _pilot():
        return getattr(requests, verb)(win.base + path, timeout=timeout)
    if win.port != PILOT_PORT or win.profile != _pilot_dir("PublicCourtBrowser"):
        raise CdpError("Local pilot refused foreign browser.")
    _pilot_require_owner()
    import requests as direct_requests
    with direct_requests.Session() as session:
        session.trust_env = False
        response = getattr(session, verb)(win.base + path, timeout=timeout, allow_redirects=False)
        if 300 <= response.status_code < 400:
            raise CdpError("Local pilot refused redirected DevTools request.")
        return response



class CdpError(Exception):
    pass


ENGINES = {"ego": "Браузер ego lite (рекомендуется)", "chrome": "Отдельное окно Chrome программы"}
_engine = None              # выбор, заданный программой явно (set_engine); иначе - из настроек
_cache = (0.0, None)


def set_engine(name):
    """Задать исполнитель явно (окно настроек после сохранения). None - снова читать из настроек."""
    global _engine, _cache
    _engine = name if name in ENGINES else None
    _cache = (0.0, None)


def configured_engine():
    """Выбор в настройках («browser_engine», по умолчанию ego). Читается не чаще раза в 30 секунд: сервер
    инструментов Claude - отдельный процесс и узнаёт о смене выбора из базы."""
    global _cache
    if _engine:
        return _engine
    t, v = _cache
    if v and time.time() - t < 30:
        return v
    v = "ego"
    try:
        import sqlite3
        from .paths import db_path
        p = db_path()
        if Path(p).exists():
            con = sqlite3.connect(f"file:{Path(p).as_posix()}?mode=ro", uri=True, timeout=5)
            try:
                row = con.execute("SELECT value FROM settings WHERE key = 'browser_engine'").fetchone()
            finally:
                con.close()
            v = (row[0] if row else "") or "ego"
    except Exception:  # noqa — база недоступна (проверки, первый запуск): исполнитель по умолчанию
        pass
    v = v if v in ENGINES else "ego"
    _cache = (time.time(), v)
    return v


def engine():
    """Фактический исполнитель: ego, если выбран и установлен; иначе окно Chrome."""
    if _pilot():
        return "chrome"
    if configured_engine() == "ego":
        from . import ego
        if ego.available():
            return "ego"
    return "chrome"


def Chrome(profile: Path = None, port: int = DEFAULT_PORT, exe: str = None, extra_args=()):
    """Браузер программы. Явно указанный exe или ключи запуска (проверки) - всегда окно Chrome."""
    if _pilot():
        return ChromeWindow(_pilot_dir("PublicCourtBrowser"), PILOT_PORT)
    if exe is None and not extra_args and engine() == "ego":
        from .ego import Ego
        return Ego()
    if profile is None:
        from .gas import profile_dir
        profile = profile_dir()
    return ChromeWindow(profile, port, exe, extra_args)


_launch_locks = {}


def _launch_lock(port):
    import threading
    return _launch_locks.setdefault(int(port), threading.Lock())


class ChromeWindow:
    kind = "chrome"

    def __init__(self, profile: Path, port: int = DEFAULT_PORT, exe: str = None, extra_args=()):
        if _pilot():
            profile, port, exe, extra_args = _pilot_dir("PublicCourtBrowser"), PILOT_PORT, None, ()
        self.profile = Path(profile)
        self.port = port
        self.exe = exe
        self.extra_args = list(extra_args)     # для проверок: например, --headless=new

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    @property
    def key(self):
        return chrome_key(self.port)

    def running(self) -> bool:
        if _pilot() and not _pilot_owner():
            return False
        try:
            return _http(self, "get", "/json/version", 2).ok
        except (requests.RequestException, CdpError):
            return False

    def launch(self, url="about:blank", wait=15, minimized=False):
        """Запуск окна. Одновременные вызовы в одном процессе (проверка КАД и mos-gorsud.ru в разных потоках) не
        запускают второе окно с тем же профилем. minimized - окно открывается свёрнутым (фоновая проверка: окно
        не появляется поверх работы пользователя и не забирает фокус)."""
        if _pilot():
            url = _pilot_url(url)
        with _launch_lock(self.port):
            if self.running():
                return True
            ok = self._launch(url, wait)
        if minimized:
            self.minimize()
        return ok

    def minimize(self):
        """Свернуть окно браузера программы (Browser.setWindowBounds). Ошибка не мешает работе."""
        try:
            pages = self.pages()
            if not pages:
                return False
            ws = _http(self, "get", "/json/version", 5).json()["webSocketDebuggerUrl"]
            with Tab(ws, timeout=10, activity=False) as b:
                wid = b.call("Browser.getWindowForTarget", targetId=pages[0]["id"], timeout=10)["windowId"]
                b.call("Browser.setWindowBounds", windowId=wid, bounds={"windowState": "minimized"}, timeout=10)
            return True
        except Exception:  # noqa - без окна (headless) или старый Chrome: окно остаётся как есть
            return False

    def _launch(self, url, wait):
        global _pilot_process
        if _pilot():
            return self._launch_pilot(url, wait)
        exe = self.exe
        if not exe:
            from .browser import find
            exe = find("chrome") or find("edge")
        if not exe:
            raise CdpError("Не найден Google Chrome (или Microsoft Edge) — установите Chrome.")
        self.profile.mkdir(parents=True, exist_ok=True)
        args = [exe, f"--remote-debugging-port={self.port}", f"--remote-allow-origins=http://127.0.0.1:{self.port}",
                f"--user-data-dir={self.profile}", "--no-first-run", "--no-default-browser-check", *self.extra_args, url]
        flags = 0x00000008 if os.name == "nt" else 0     # DETACHED_PROCESS
        subprocess.Popen(args, close_fds=True, creationflags=flags, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        t0 = time.time()
        while time.time() - t0 < wait:
            if self.running():
                touch(self.key)
                try:                     # окно открыто программой: его первые вкладки - вкладки программы
                    for p in self.pages():
                        own_add(self.key, p.get("id"))
                except CdpError:
                    pass
                return True
            time.sleep(0.5)
        raise CdpError("Chrome запущен, но не отвечает на порту управления. Закройте окно ГАС «Правосудие» и повторите.")

    def _launch_pilot(self, url, wait):
        global _pilot_process, _pilot_exit_registered
        import psutil
        from .browser import _candidates
        url = _pilot_url(url)
        if _pilot_process is not None and _pilot_process[0].poll() is None:
            raise CdpError("Local pilot already owns a browser which is not responding.")
        _pilot_port_free()
        profile = _pilot_dir("PublicCourtBrowser", create=True)
        _pilot_dir("PublicCourtBrowserState", create=True)
        candidates = [p for kind in ("chrome", "edge") for p in _candidates(kind) if p.is_file()]
        if not candidates:
            raise CdpError("Local pilot could not find installed Chrome or Edge in standard installation directories.")
        exe = str(candidates[0].resolve(strict=True))
        if Path(exe).name.lower() not in ("chrome.exe", "msedge.exe", "chrome", "chromium", "google-chrome"):
            raise CdpError("Local pilot refused unknown browser executable.")
        args = [exe, f"--remote-debugging-port={PILOT_PORT}", "--remote-debugging-address=127.0.0.1",
                f"--remote-allow-origins=http://127.0.0.1:{PILOT_PORT}", f"--user-data-dir={profile}",
                "--no-first-run", "--no-default-browser-check", "--disable-sync", "--disable-extensions",
                "--disable-background-networking", "--disable-default-apps", "--disable-background-mode", url]
        flags = 0x00000008 if os.name == "nt" else 0
        proc = subprocess.Popen(args, close_fds=True, creationflags=flags, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            _pilot_process = (proc, psutil.Process(proc.pid).create_time(), exe, profile)
            end = time.monotonic() + min(30, max(1, wait))
            while time.monotonic() < end and proc.poll() is None:
                if self.running():
                    touch(self.key)
                    for p in self.pages():
                        own_add(self.key, p.get("id"))
                    if not _pilot_exit_registered:
                        import atexit
                        atexit.register(_pilot_exit_cleanup)
                        _pilot_exit_registered = True
                    return True
                time.sleep(0.5)
            raise CdpError("Local pilot browser launch timed out; no external browser attached.")
        except BaseException:
            # This exact Popen handle is ours; never find or terminate processes by name.
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            if proc.poll() is not None:
                _pilot_process = None
            raise

    def shutdown(self):
        """Закрыть окно браузера (все вкладки) через порт управления."""
        if not self.running():
            return False
        if _pilot():
            pages = self.pages()
            if holds(self.key) or handoffs(self.key, pages) or any(p.get("id") not in own_ids(self.key) for p in pages):
                return False
        try:
            ws = _http(self, "get", "/json/version", 5).json()["webSocketDebuggerUrl"]
        except (requests.RequestException, ValueError, KeyError) as ex:
            raise CdpError(f"Нет связи с окном браузера: {ex}")
        t = Tab(ws, timeout=10)
        try:
            t.call("Browser.close", timeout=10)
        except Exception:  # noqa — соединение обрывается, когда браузер закрывается
            pass
        finally:
            t.close()
        return True

    def _close_background_target(self, browser, tid):
        """Close only the fresh target created by background_tab (two bounded attempts)."""
        try:
            if browser.call("Target.closeTarget", targetId=tid, timeout=10).get("success"):
                own_remove(self.key, tid)
                return True
        except Exception:  # noqa - cleanup must not mask the original check error
            pass
        try:
            # Browser-level websocket may be broken, but the HTTP endpoint can still respond.
            # Do not remove the ownership marker unless the target is actually gone.
            if tid in {p.get("id") for p in self.pages()}:
                _http(self, "get", f"/json/close/{quote(tid, safe='')}", 5)
            if tid not in {p.get("id") for p in self.pages()}:
                own_remove(self.key, tid)
                return True
        except Exception:  # noqa - keep ownership for the next idle check
            pass
        return False

    def background_tab(self, url="about:blank"):
        """Вкладка в фоне; отдельная вкладка закрывается даже при сбое проверки."""
        if _pilot():
            url = _pilot_url(url)
        @contextlib.contextmanager
        def ctx():
            # Cross-process protection while a monitoring tab is in use.
            with hold(self.key, "фоновая вкладка проверки"):
                try:
                    ws = _http(self, "get", "/json/version", 5).json()["webSocketDebuggerUrl"]
                except (requests.RequestException, ValueError, KeyError) as ex:
                    raise CdpError(f"Нет связи с окном браузера: {ex}")
                browser = Tab(ws)
                try:
                    tid = browser.call("Target.createTarget", url=url, background=True)["targetId"]
                    own_add(self.key, tid)
                    try:
                        with Tab(f"ws://127.0.0.1:{self.port}/devtools/page/{tid}") as tab:
                            yield tab
                    finally:
                        self._close_background_target(browser, tid)
                finally:
                    browser.close()
        return ctx()

    def pages(self):
        if _pilot() and not _pilot_owner():
            return []
        try:
            return [t for t in _http(self, "get", "/json/list", 5).json() if t.get("type") == "page"]
        except (requests.RequestException, ValueError) as ex:
            raise CdpError(f"Нет связи с окном браузера ГАС «Правосудие»: {ex}")

    def tab(self, host_prefix, url=None):
        """Вкладка, адрес которой начинается с host_prefix; если такой нет — открывается новая (url)."""
        if _pilot():
            target = _pilot_url(url or host_prefix)
            # Public adapters use exact URLs; no cabinet-prefix reuse.
            host_prefix = target
        for t in self.pages():
            if (t.get("url", "") == host_prefix if _pilot() else t.get("url", "").startswith(host_prefix)):
                return Tab(t["webSocketDebuggerUrl"])
        target = _pilot_url(url or host_prefix) if _pilot() else url or host_prefix
        try:
            r = _http(self, "put", "/json/new?" + quote(target, safe=":/?&=%"), 5)
            if r.status_code == 405:        # старые версии Chrome принимают только GET
                r = _http(self, "get", "/json/new?" + quote(target, safe=":/?&=%"), 5)
            info = r.json()
            own_add(self.key, info.get("id"))
            return Tab(info["webSocketDebuggerUrl"])
        except (requests.RequestException, ValueError, KeyError) as ex:
            raise CdpError(f"Не удалось открыть вкладку: {ex}")


class Tab:
    def __init__(self, ws_url, timeout=60, activity=True):
        if _pilot():
            _pilot_ws(ws_url)
            _pilot_require_owner()
        """activity=False - обращения не считаются работой программы (осмотр вкладок в close_idle)."""
        import websocket
        try:
            kw = {"http_no_proxy": ["127.0.0.1"]} if _pilot() else {}
            self.ws = websocket.create_connection(ws_url, timeout=timeout, suppress_origin=True, **kw)
        except Exception as ex:  # noqa
            raise CdpError(f"Нет связи с вкладкой браузера: {ex}")
        self._id = 0
        self.events = []
        try:
            self.key = chrome_key(urlparse(ws_url).port)
        except (ValueError, TypeError):
            self.key = None
        self._key = self.key if activity else None          # отметка активности (close_idle)
        m = re.search(r"/devtools/page/([^/?#]+)", ws_url or "")
        self.target_id = m.group(1) if m else None

    def close(self):
        try:
            self.ws.close()
        except Exception:  # noqa
            pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()

    def call(self, method, timeout=60, **params):
        if _pilot():
            _pilot_require_owner()
            if method not in {"Page.enable", "Page.navigate", "Page.bringToFront", "Runtime.evaluate",
                              "Target.createTarget", "Target.closeTarget", "Browser.getWindowForTarget",
                              "Browser.setWindowBounds", "Browser.close"}:
                raise CdpError("Local pilot refused non-public CDP command.")
            if method in {"Page.navigate", "Target.createTarget"}:
                params["url"] = _pilot_url(params.get("url"))
            if method == "Target.closeTarget" and params.get("targetId") not in own_ids(self.key):
                raise CdpError("Local pilot refused closing an unowned browser tab.")
            if method == "Runtime.evaluate":
                if not self.target_id:
                    raise CdpError("Local pilot refused browser-level script.")
                loc = self._call_raw("Runtime.evaluate", timeout=min(timeout, 10), expression="location.href",
                                     returnByValue=True).get("result", {}).get("value")
                _pilot_url(loc)
        return self._call_raw(method, timeout=timeout, **params)

    def _call_raw(self, method, timeout=60, **params):
        if self._key:
            touch(self._key)              # работа программы во вкладке - не простой (close_idle)
        self._id += 1
        mid = self._id
        self.ws.settimeout(timeout)
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params}))
        t0 = time.time()
        while True:
            if time.time() - t0 > timeout:
                raise CdpError(f"Браузер не ответил ({method}).")
            try:
                msg = json.loads(self.ws.recv())
            except Exception as ex:  # noqa
                raise CdpError(f"Связь с браузером прервана: {ex}")
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CdpError(f"{method}: {msg['error'].get('message')}")
                return msg.get("result", {})
            if "method" in msg:
                self.events.append(msg)

    def eval(self, js, timeout=60):
        """Выполняет JavaScript в странице; для async-функций дожидается результата. Возвращает значение."""
        r = self.call("Runtime.evaluate", timeout=timeout + 5, expression=js, awaitPromise=True,
                      returnByValue=True, userGesture=True)
        if r.get("exceptionDetails"):
            d = r["exceptionDetails"]
            raise CdpError("Ошибка на странице: " + (d.get("exception", {}).get("description") or d.get("text") or ""))
        return r.get("result", {}).get("value")

    def navigate(self, url, ready_js="document.readyState === 'complete'", timeout=40):
        self.call("Page.enable")
        self.call("Page.navigate", url=url)
        return self.wait(ready_js, timeout)

    def wait(self, cond_js, timeout=30, step=0.5):
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                if self.eval(f"(() => {{ try {{ return !!({cond_js}); }} catch (e) {{ return false; }} }})()", timeout=10):
                    return True
            except CdpError:
                pass          # страница перезагружается
            time.sleep(step)
        return False

    def wait_event(self, name, timeout=15):
        """Ожидание события протокола (например, Page.fileChooserOpened)."""
        return self.wait_for(lambda ev: ev.get("method") == name, timeout)

    def wait_for(self, pred, timeout=15):
        """Ожидание события протокола, удовлетворяющего условию pred(событие)."""
        for i, ev in enumerate(self.events):
            if pred(ev):
                return self.events.pop(i)
        t0 = time.time()
        self.ws.settimeout(1)
        while time.time() - t0 < timeout:
            try:
                msg = json.loads(self.ws.recv())
            except Exception:  # noqa — таймаут чтения
                continue
            if "method" not in msg:
                continue
            if pred(msg):
                return msg
            self.events.append(msg)
            if len(self.events) > 2000:
                del self.events[:1000]
        return None



# ---------------------------------------------------------------- закрытие по простою (план 7.5, находка Н8)
# Порог простоя. 30 минут: (1) равен интервалу чтения ГАС и личного кабинета по умолчанию (gas_interval = 30) -
# при чтении «по интервалу» окно используется не реже, и его закрытие отключило бы это чтение (service.py читает
# порталы, только если окно открыто), поэтому в этом режиме служба передаёт busy; (2) больше простоя моста ego
# (ego.IDLE_MINUTES = 20), то есть порядок прежний: сначала мост ego сам закрывает свои вкладки; (3) повторный
# запуск окна дёшев (0,5 с без окна на Linux, карточка OPT-W5B-01; на Windows с окном - замер разработчика), а
# вход на порталы после закрытия окна может потребовать одноразового кода от пользователя (сеансовые файлы cookie
# не переживают закрытие браузера) - поэтому порог не короче получаса: проверка всех дел и чтение порталов, идущие подряд, выполняются в одном окне.
IDLE_CLOSE_S = 30 * 60
KEEP_BEFORE_WORK_S = 15 * 60     # плановая работа с браузером ближе этого срока - окно сохраняется
HANDOFF_TTL_S = 4 * 3600         # форма, переданная человеку: отметка действует не дольше 4 часов
HOLD_STALE_S = 6 * 3600          # признак «вход / капча / подача» старше этого - остаток аварийно завершённого процесса
INSPECT_TIMEOUT_S = 20          # осмотр одной вкладки; не ответила - окно не закрывается
_TOUCH_EVERY = 10.0              # отметка активности на диске не чаще раза в 10 с на процесс
_touched = {}
_BLANK = ("about:blank", "chrome://newtab", "chrome://new-tab-page", "chrome-search://", "edge://newtab")


def chrome_key(port):
    return f"chrome-{int(port)}"


def state_dir() -> Path:
    """Общая для процессов программы на этом компьютере папка состояния браузера: отметки активности, вкладки
    программы, признаки «вход / капча / подача». Не в рабочей папке: она может синхронизироваться OneDrive, а эти
    сведения относятся только к браузеру этого компьютера."""
    if _pilot():
        return _pilot_dir("PublicCourtBrowserState", create=True)
    d = Path(os.environ.get("COURTMON_BROWSER_STATE") or (Path(tempfile.gettempdir()) / "CourtMonitor-browser"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def touch(key, force=False):
    """Отметка «программа работает с браузером» (общая для окна, серверов MCP и бота). Ошибка диска не мешает работе."""
    now = time.time()
    if not force and now - _touched.get(key, 0) < _TOUCH_EVERY:
        return
    _touched[key] = now
    try:
        p = state_dir() / f"activity-{key}"
        p.touch()
        os.utime(p, (now, now))
    except OSError:
        pass


def last_activity(key):
    """Время последней отметки активности или None (отметки нет - простой не считается доказанным)."""
    try:
        return (state_dir() / f"activity-{key}").stat().st_mtime
    except OSError:
        return None


def _own_dir(key):
    return state_dir() / f"own-{key}"


def own_add(key, target_id):
    if not target_id:
        return
    try:
        d = _own_dir(key)
        d.mkdir(exist_ok=True)
        (d / str(target_id)).touch()
    except OSError:
        pass


def own_remove(key, target_id):
    try:
        (_own_dir(key) / str(target_id)).unlink()
    except OSError:
        pass


def own_ids(key):
    try:
        return {p.name for p in _own_dir(key).iterdir()}
    except OSError:
        return set()


def _pid_alive(pid):
    try:
        import psutil
        return psutil.pid_exists(int(pid))
    except Exception:  # noqa - без psutil: считаем живым (осторожно - окно не закрывается)
        return True


@contextlib.contextmanager
def hold(key, reason):
    """Признак «вход, капча, подача документов»: пока он есть (в любом процессе программы), закрытие по простою
    запрещено. Снимается при выходе из блока; остаток аварийно завершённого процесса не учитывается."""
    p = None
    try:
        p = state_dir() / f"hold-{key}-{os.getpid()}-{time.monotonic_ns()}"
        p.write_text(json.dumps({"reason": reason, "pid": os.getpid(), "at": time.time()}, ensure_ascii=False),
                     encoding="utf-8")
    except OSError:
        p = None
    touch(key, force=True)
    try:
        yield
    finally:
        touch(key, force=True)
        if p is not None:
            try:
                p.unlink()
            except OSError:
                pass


def holds(key, now=None):
    """Действующие признаки «вход / капча / подача»: [причина]."""
    now = time.time() if now is None else now
    out = []
    try:
        files = list(state_dir().glob(f"hold-{key}-*"))
    except OSError:
        return out
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if now - float(d.get("at") or 0) > HOLD_STALE_S or not _pid_alive(d.get("pid") or 0):
            continue
        out.append(str(d.get("reason") or "работа"))
    return out


# ---- форма, переданная человеку (план 7.5: «подача документов - автоматическое закрытие запрещено»)
def _tab_ident(tab):
    """(ключ браузера, вкладка) для cdp.Tab и ego.EgoTab."""
    eg = getattr(tab, "ego", None)
    if eg is not None:
        return getattr(eg, "key", None), getattr(tab, "label", None)
    return getattr(tab, "key", None), getattr(tab, "target_id", None)


def handoff(tab, reason, url=None):
    """Отметка «программа заполнила форму (или открыла вход) и передала её человеку». Пока отметка действует,
    браузер программы не закрывается по простою - независимо от фокуса. Снимается, когда вкладку закрыли, когда
    вкладка ушла с адреса формы (отправка, переход) или через HANDOFF_TTL_S. Ошибка диска не мешает работе."""
    key, target = _tab_ident(tab)
    if not key or not target:
        return False
    if url is None:
        try:
            url = tab.eval("location.href", timeout=10) or ""
        except Exception:  # noqa
            url = ""
    if _is_blank(url) or (url or "").startswith("data:"):
        url = ""                           # адрес ещё не открылся - отметка снимается по закрытию вкладки или сроку
    try:
        p = state_dir() / f"handoff-{key}-{_safe(target)}"
        p.write_text(json.dumps({"reason": reason, "target": target, "url": url, "at": time.time()},
                                ensure_ascii=False), encoding="utf-8")
    except OSError:
        return False
    touch(key, force=True)
    return True


def _safe(s):
    return re.sub(r"[^0-9A-Za-z_.-]", "_", str(s))[:80]


def _same_place(a, b):
    pa, pb = urlparse(a or ""), urlparse(b or "")
    return (pa.netloc.lower(), pa.path.rstrip("/")) == (pb.netloc.lower(), pb.path.rstrip("/"))


def handoffs(key, pages=None, now=None):
    """Действующие отметки «форма у человека»: [причина]. pages - [{'id', 'url'}] текущих вкладок: отметки
    закрытых вкладок и вкладок, ушедших с адреса формы, снимаются; без pages снимаются только просроченные."""
    now = time.time() if now is None else now
    out = []
    try:
        files = list(state_dir().glob(f"handoff-{key}-*"))
    except OSError:
        return out
    by_id = {str(p.get("id")): p.get("url", "") for p in pages} if pages is not None else None
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        gone = now - float(d.get("at") or 0) > HANDOFF_TTL_S
        if by_id is not None and not gone:
            t = str(d.get("target"))
            gone = t not in by_id or bool(d.get("url") and by_id[t] and not _same_place(d["url"], by_id[t]))
        if gone:
            try:
                f.unlink()
            except OSError:
                pass
            continue
        out.append(str(d.get("reason") or "форма передана пользователю"))
    return out


# Состояние вкладки: фокус (пользователь в этой вкладке), вход, капча, заполненная форма или выбранный файл.
PAGE_STATE_JS = r"""(() => {
  const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const any = (sel, f) => Array.from(document.querySelectorAll(sel)).some(f || vis);
  const u = location.href;
  const own = document.documentElement.hasAttribute('data-cm-own-fields');
  return {
    url: u, focus: document.hasFocus(), visible: document.visibilityState === 'visible',
    login: /(^|\.)esia\.gosuslugi\.ru|login\.mos\.ru|\/auth|\/login/i.test(location.host + location.pathname)
           || any('input[type=password]'),
    captcha: any('[id*=captcha i], [class*=captcha i], iframe[src*=captcha i], .g-recaptcha, .smart-captcha, .b-checking'),
    form: any('textarea', e => (e.value || '').trim().length > 0)
          || any('input[type=file]', e => e.files && e.files.length > 0)
          || any('[contenteditable=true]', e => vis(e) && (e.innerText || '').trim().length > 0)
          // изменённые поля (заполнил человек или программа перед передачей формы человеку); поля, которые программа
          // меняет при чтении (период поиска в ГАС), помечены data-cm-own-fields и не считаются
          || (!own && (any('input:not([type]), input[type=text], input[type=email], input[type=tel], input[type=number], '
                          + 'input[type=date], input[type=search], input[type=url]',
                          e => vis(e) && (e.value || '') !== (e.defaultValue || '') && (e.value || '').trim().length > 0)
                    || any('select', e => vis(e) && Array.from(e.options).some(o => o.selected !== o.defaultSelected)
                                        && !(e.selectedIndex === 0 && !Array.from(e.options).some(o => o.defaultSelected)))
                    || any('input[type=checkbox], input[type=radio]', e => vis(e) && e.checked !== e.defaultChecked)))
  };
})()"""


def page_reason(st):
    """Причина не закрывать по состоянию вкладки (PAGE_STATE_JS) или пустая строка."""
    if not isinstance(st, dict):
        return "состояние вкладки не определено"
    if st.get("focus"):
        return "пользователь работает в окне браузера"
    if st.get("captcha"):
        return "на странице проверка браузера или капча"
    if st.get("login"):
        return "на странице вход"
    if st.get("form"):
        return "на странице заполненная форма или выбранный файл (подача документов)"
    return ""


def _is_blank(url):
    return not url or url.startswith(_BLANK)


def _verify_profile(port, profile):
    """Порт управления принадлежит браузеру с профилем программы? True/False; None - проверить нельзя.
    Только чтение командных строк процессов; процессы не завершаются."""
    if profile is None:
        return None
    try:
        import psutil
    except Exception:  # noqa
        return None
    want_port = f"--remote-debugging-port={int(port)}"
    want_prof = os.path.normcase(os.path.abspath(str(profile)))
    seen = False
    try:
        it = psutil.process_iter(["cmdline"])
    except Exception:  # noqa
        return None
    for pr in it:
        try:
            cmd = pr.info.get("cmdline") or []
        except Exception:  # noqa
            continue
        if want_port not in cmd:
            continue
        seen = True
        for a in cmd:
            if a.startswith("--user-data-dir="):
                got = os.path.normcase(os.path.abspath(a[16:].strip('"')))
                if got == want_prof:
                    return True
    return False if seen else None


def _busy(busy):
    try:
        v = busy() if callable(busy) else busy
    except Exception as ex:  # noqa - служба не смогла ответить: осторожно, не закрывать
        return f"занятость не определена: {ex}"
    if not v:
        return ""
    return v if isinstance(v, str) else "выполняется задача программы"


def idle_reason(key, *, idle_s=IDLE_CLOSE_S, busy=False, next_work_s=None, now=None):
    """Общая часть решения: причина не закрывать или пустая строка (простой доказан)."""
    now = time.time() if now is None else now
    b = _busy(busy)
    if b:
        return b
    if next_work_s is not None and next_work_s < KEEP_BEFORE_WORK_S:
        return "скоро плановая работа с браузером"
    h = holds(key, now)
    if h:
        return "идёт " + ", ".join(sorted(set(h)))
    last = last_activity(key)
    if last is None:
        touch(key, force=True)            # отсчёт простоя начинается с первого наблюдения
        return "простой ещё не измерен"
    if now - last < idle_s:
        return f"простой {int(now - last)} с меньше порога {int(idle_s)} с"
    return ""


def close_idle(db=None, *, busy=False, next_job_in=None, idle_s=IDLE_CLOSE_S, log=None, profile=None, port=None) -> bool:
    """Закрытие браузера программы после длительного простоя (план, раздел 7.5; контракт W5-A, PR #25).
    Возвращает True, если что-то закрыто (вкладки или окно). Вызывает фоновая служба не из потока интерфейса
    (до нескольких секунд), db - база, открытая в вызывающем потоке.

    busy - bool, строка-причина или функция без аргументов: у службы идёт работа с браузером (True - ничего не
    закрывается). next_job_in - через сколько секунд плановая работа с браузером (None - нет); ближе
    KEEP_BEFORE_WORK_S - браузер сохраняется. Кроме того, по настройкам базы браузер сохраняется при чтении порталов
    «по интервалу» (gas.keep_browser_reason). log(текст) - причина решения для журнала (по умолчанию молча).

    Окно Chrome программы: закрываются только вкладки, открытые программой, затем окно (Browser.close по порту
    управления, только если по командной строке процесса подтверждено, что это окно с профилем программы). Не
    закрывается ничего, если пользователь работает в окне (фокус), если на любой вкладке вход, капча, заполненная
    форма или выбранный файл, если идёт вход / капча / подача в любом процессе программы (hold), если простой меньше
    idle_s. Если в окне есть вкладки, открытые не программой, или владельца окна проверить нельзя - закрываются
    только вкладки программы. ego: закрываются только вкладки и пространство задач CourtMonitor (ego.close_idle).
    Процессы браузеров по имени не завершаются никогда.

    Ограничение: «пользователь работает» определяется по фокусу (document.hasFocus: окно браузера - активное окно
    Windows и вкладка выбрана). Если пользователь ушёл, оставив окно браузера активным, оно не закрывается."""
    say = log or (lambda _m: None)
    keep = ""
    if db is not None:
        try:
            from .gas import keep_browser_reason
            keep = keep_browser_reason(db)
        except Exception as ex:  # noqa - настройки не прочитаны: осторожно, не закрывать
            keep = f"настройки не прочитаны: {ex}"
    reason = keep or busy
    done = False
    try:
        from . import ego
        if not _pilot() and ego.available():
            done = ego._close_idle(idle_s=idle_s, busy=reason, next_work_s=next_job_in, log=log) or done
    except Exception as ex:  # noqa - ошибка ego не мешает окну Chrome
        say(f"ego: {ex}")
    from .gas import port_of, profile_dir
    win = ChromeWindow(profile if profile is not None else profile_dir(), port if port is not None else port_of(db))
    if not win.running():
        return done
    return _close_window_idle(win, idle_s=idle_s, busy=reason, next_work_s=next_job_in, say=say) or done


def _close_window_idle(win, *, idle_s, busy, next_work_s, say):
    key = win.key
    why = idle_reason(key, idle_s=idle_s, busy=busy, next_work_s=next_work_s)
    if why:
        say(f"Окно браузера программы не закрыто: {why}")
        return False
    try:
        pages = win.pages()
    except CdpError as ex:
        say(f"Окно браузера программы не закрыто: {ex}")
        return False
    own = own_ids(key)
    for d in own - {p.get("id") for p in pages}:     # вкладки, которых уже нет
        own_remove(key, d)
    ho = handoffs(key, pages)
    if ho:
        say(f"Окно браузера программы не закрыто: форма передана пользователю ({', '.join(sorted(set(ho)))})")
        return False
    for p in pages:
        try:
            with Tab(p["webSocketDebuggerUrl"], timeout=INSPECT_TIMEOUT_S, activity=False) as t:
                st = t.eval(PAGE_STATE_JS, timeout=INSPECT_TIMEOUT_S)
        except (CdpError, KeyError) as ex:
            st = None
            if _is_blank(p.get("url")):
                continue
            say(f"Окно браузера программы не закрыто: вкладка {p.get('url', '')[:80]} не ответила ({ex})")
            return False
        why = page_reason(st)
        if why:
            say(f"Окно браузера программы не закрыто: {why} ({(st or {}).get('url', p.get('url', ''))[:80]})")
            return False
    foreign = [p for p in pages if p.get("id") not in own]  # even a user's blank tab is not ours
    # повторная проверка перед действием: за время осмотра вкладок могла начаться работа (другой процесс)
    why = idle_reason(key, idle_s=idle_s, busy=busy, next_work_s=next_work_s)
    if why:
        say(f"Окно браузера программы не закрыто: {why}")
        return False
    whole = not foreign and (_pilot_owner() if _pilot() else _verify_profile(win.port, win.profile) is True)
    mine = [p for p in pages if p.get("id") in own]
    if not whole:
        # окно не только программы (или владельца не проверить): закрываются только её вкладки, окно остаётся
        keep_one = len(mine) == len(pages)          # закрытие последней вкладки закрыло бы и окно
        closed = 0
        for p in mine[:-1] if keep_one else mine:
            try:
                _http(win, "get", f"/json/close/{quote(p['id'], safe='')}", 5)
                own_remove(key, p["id"])
                closed += 1
            except requests.RequestException:
                pass
        say(f"Простой браузера: закрыто вкладок программы {closed}; окно оставлено "
            + ("(в нём есть вкладки пользователя)" if foreign else "(не удалось подтвердить, что это окно программы)"))
        return closed > 0
    for p in mine:
        try:
            _http(win, "get", f"/json/close/{quote(p['id'], safe='')}", 5)
        except requests.RequestException:
            pass
        own_remove(key, p["id"])
    try:
        if win.running():
            win.shutdown()
    except CdpError as ex:
        say(f"Окно браузера программы не закрыто: {ex}")
        return False
    say(f"Окно браузера программы закрыто после простоя {int(idle_s // 60)} мин и более")
    return True
