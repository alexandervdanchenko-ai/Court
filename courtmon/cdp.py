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
import json
import os
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

import requests

DEFAULT_PORT = 9223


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
    if configured_engine() == "ego":
        from . import ego
        if ego.available():
            return "ego"
    return "chrome"


def Chrome(profile: Path = None, port: int = DEFAULT_PORT, exe: str = None, extra_args=()):
    """Браузер программы. Явно указанный exe или ключи запуска (проверки) - всегда окно Chrome."""
    if exe is None and not extra_args and engine() == "ego":
        from .ego import Ego
        return Ego()
    if profile is None:
        from .gas import profile_dir
        profile = profile_dir()
    return ChromeWindow(profile, port, exe, extra_args)


class ChromeWindow:
    kind = "chrome"

    def __init__(self, profile: Path, port: int = DEFAULT_PORT, exe: str = None, extra_args=()):
        self.profile = Path(profile)
        self.port = port
        self.exe = exe
        self.extra_args = list(extra_args)     # для проверок: например, --headless=new

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def running(self) -> bool:
        try:
            return requests.get(self.base + "/json/version", timeout=2).ok
        except requests.RequestException:
            return False

    def launch(self, url="about:blank", wait=15):
        if self.running():
            return True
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
                return True
            time.sleep(0.5)
        raise CdpError("Chrome запущен, но не отвечает на порту управления. Закройте окно ГАС «Правосудие» и повторите.")

    def shutdown(self):
        """Закрыть окно браузера (все вкладки) через порт управления."""
        if not self.running():
            return False
        try:
            ws = requests.get(self.base + "/json/version", timeout=5).json()["webSocketDebuggerUrl"]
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

    def background_tab(self, url="about:blank"):
        """Вкладка в фоне (не выходит на передний план и не мешает работе в окне); закрывается по завершении."""
        import contextlib

        @contextlib.contextmanager
        def ctx():
            try:
                ws = requests.get(self.base + "/json/version", timeout=5).json()["webSocketDebuggerUrl"]
            except (requests.RequestException, ValueError, KeyError) as ex:
                raise CdpError(f"Нет связи с окном браузера: {ex}")
            browser = Tab(ws)
            try:
                tid = browser.call("Target.createTarget", url=url, background=True)["targetId"]
                tab = Tab(f"ws://127.0.0.1:{self.port}/devtools/page/{tid}")
                try:
                    yield tab
                finally:
                    tab.close()
                    try:
                        browser.call("Target.closeTarget", targetId=tid, timeout=10)
                    except CdpError:
                        pass
            finally:
                browser.close()
        return ctx()

    def pages(self):
        try:
            return [t for t in requests.get(self.base + "/json/list", timeout=5).json() if t.get("type") == "page"]
        except (requests.RequestException, ValueError) as ex:
            raise CdpError(f"Нет связи с окном браузера ГАС «Правосудие»: {ex}")

    def tab(self, host_prefix, url=None):
        """Вкладка, адрес которой начинается с host_prefix; если такой нет — открывается новая (url)."""
        for t in self.pages():
            if t.get("url", "").startswith(host_prefix):
                return Tab(t["webSocketDebuggerUrl"])
        target = url or host_prefix
        try:
            r = requests.put(self.base + "/json/new?" + quote(target, safe=":/?&=%"), timeout=5)
            if r.status_code == 405:        # старые версии Chrome принимают только GET
                r = requests.get(self.base + "/json/new?" + quote(target, safe=":/?&=%"), timeout=5)
            return Tab(r.json()["webSocketDebuggerUrl"])
        except (requests.RequestException, ValueError, KeyError) as ex:
            raise CdpError(f"Не удалось открыть вкладку: {ex}")


class Tab:
    def __init__(self, ws_url, timeout=60):
        import websocket
        try:
            self.ws = websocket.create_connection(ws_url, timeout=timeout, suppress_origin=True)
        except Exception as ex:  # noqa
            raise CdpError(f"Нет связи с вкладкой браузера: {ex}")
        self._id = 0
        self.events = []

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
