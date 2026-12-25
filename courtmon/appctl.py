"""Управление запущенной программой из сервера инструментов Claude (MCP): состояние, обновление, перезапуск, запуск.

Claude работает с компьютером пользователя через Claude Desktop и не всегда может нажимать кнопки в окне программы
(окна браузеров перехватывают передний план, связь бывает неустойчивой). Поэтому сервер инструментов передаёт команды
запущенной программе по её локальному каналу (тот же канал, через который повторный запуск показывает окно):

    status  — ответ JSON: версия и сборка запущенной программы, процесс, файл, состояние обновления;
    update  — проверить выпуски на GitHub и установить новую версию (загрузка, проверка подписи сборки и
              контрольной суммы, установка и перезапуск — тем же путём, что и автоматическое обновление);
    restart — перезапустить программу;
    show    — показать окно.

Откат на предыдущую версию (rollback, W3-A3) выполняется самим вызывающим процессом (сервер инструментов, окно,
командная строка): переключение указателя новой раскладки на previous с проверкой манифеста и совместимости схемы
базы, затем перезапуск окна, если оно запущено (окно новой версии не нужно для отката - оно может и не запускаться).

Набор команд закрытый: произвольные команды Windows через этот канал не выполняются. Канал локальный (именованный
канал Windows текущего пользователя) и из сети недоступен.
"""
import getpass
import errno
import json
import os
import subprocess
import sys
import time

from .product_scope import product_name
PIPE_NAME = f"{product_name()}-{getpass.getuser()}"
COMMANDS = ("status", "update", "restart", "show")
_APP = []


def local_message(window, connection, data, *, commercial_mode):
    """Dispatch one notification-channel command; commercial never reaches legacy exit.

    The commercially scoped QLocalServer is OS-user-only. Its protocol is the
    existing exact ASCII status/update/restart/show commands (version changes
    still denied by the commercial remote_command handler). No arbitrary
    control bytes, legacy handover or second command on one connection.
    """
    # Unknown mode must never fall through to personal handover.
    if commercial_mode is not False and connection.property("got"):
        return
    connection.setProperty("got", True)
    def reply(value):
        try:
            wire = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode("utf-8")
            connection.write(wire)
            connection.flush()
        except RuntimeError:
            pass

    if commercial_mode is not False:
        if commercial_mode is not True or type(data) is not bytes:
            reply({"error": "Команда недоступна."})
            return
        if data in (b"status", b"update", b"restart"):
            try:
                result = window.remote_command(data.decode("ascii"))
            except Exception:
                result = {"error": "Команда не выполнена."}
            reply(result)
        elif data == b"show":
            reply(b"ok")
            window.show_normal()
        else:
            reply({"error": "Команда недоступна."})
        return  # commercial never evaluates personal substring commands

    # Legacy personal protocol preserves its existing behavior.
    cmd = data.strip()
    if cmd in (b"status", b"update", b"restart"):
        try:
            result = window.remote_command(cmd.decode("ascii"))
        except Exception as ex:
            result = {"error": str(ex)}
        reply(result)
        return
    reply(b"ok")
    if b"quit" in data:
        window._hard_exit = True
        window.quit_app()
    elif b"ping" in data:
        window.successor_ready()
    else:
        window.show_normal()


def local_disconnected(window, connection, *, commercial_mode):
    if commercial_mode is False and not connection.property("got"):
        window.show_normal()


def _qt():
    """Ожидающие методы QLocalSocket работают и без цикла событий, но объект приложения Qt должен существовать."""
    from PySide6.QtCore import QCoreApplication
    if QCoreApplication.instance() is None:
        _APP.append(QCoreApplication([]))


def send(cmd: str, timeout_ms=4000):
    """Отправить команду запущенной программе. Возвращает текст ответа или None, если программа не запущена.

    Клиент канала - на стандартной библиотеке (OPT-W4C-01): сервер инструментов не загружает Qt (около 20 МБ) ради
    одной команды. Канал программы - QLocalServer (main.py): на Windows это именованный канал
    \\\\.\\pipe\\<PIPE_NAME> в байтовом режиме, на других системах - сокет Unix <QDir::tempPath()>/<PIPE_NAME>.
    Обмен прежний: команда ASCII без перевода строки; ответ - JSON (status, update, restart) или «ok»; программа
    соединение не закрывает, конец ответа - 200 мс тишины после данных. COURTMON_APPCTL_QT=1 - прежний клиент
    QLocalSocket (откат на два выпуска, план 12.3)."""
    if cmd not in COMMANDS:
        raise ValueError(f"Неизвестная команда: {cmd}")
    if os.environ.get("COURTMON_APPCTL_QT") == "1":
        return _send_qt(cmd, timeout_ms)
    conn = _connect(min(timeout_ms, 1500))
    if conn is None:
        return None
    data = b""
    try:
        conn.write(cmd.encode("ascii"))
        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            chunk = conn.read(0.2)            # как waitForReadyRead(200): None - тишина, b"" - канал закрыт
            if chunk:
                data += chunk
                continue
            if data or chunk == b"":
                break
    except OSError:                           # канал оборвался: что успели получить, то и ответ
        pass
    finally:
        conn.close()
    return data.decode("utf-8", "replace")


def _send_qt(cmd, timeout_ms):
    """Прежний клиент на QLocalSocket (до OPT-W4C-01)."""
    _qt()
    from PySide6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(PIPE_NAME)
    if not sock.waitForConnected(min(timeout_ms, 1500)):
        return None
    sock.write(cmd.encode("ascii"))
    sock.flush()
    sock.waitForBytesWritten(1000)
    data = b""
    deadline = time.monotonic() + timeout_ms / 1000
    while time.monotonic() < deadline:
        if sock.waitForReadyRead(200):
            data += bytes(sock.readAll())
            continue
        if data:
            break
        if sock.state() == QLocalSocket.UnconnectedState:
            break
    sock.disconnectFromServer()
    return data.decode("utf-8", "replace")


def pipe_path(name=None) -> str:
    """Полное имя канала QLocalServer с этим именем: так его строит Qt (qlocalserver_win.cpp, qlocalserver_unix.cpp)."""
    name = name or PIPE_NAME
    if os.name == "nt":
        prefix = "\\\\.\\pipe\\"
        return name if name.startswith(prefix) else prefix + name
    if name.startswith("/"):
        return name
    return os.path.normpath(os.environ.get("TMPDIR") or "/tmp") + "/" + name     # QDir::cleanPath(QDir::tempPath())


def _connect(timeout_ms):
    """Соединение с каналом программы или None (программа не запущена или не ответила за timeout_ms)."""
    return _PipeConn.open(pipe_path(), timeout_ms) if os.name == "nt" else _UnixConn.open(pipe_path(), timeout_ms)


class _UnixConn:
    def __init__(self, sock):
        self.sock = sock

    @classmethod
    def open(cls, path, timeout_ms):
        import socket
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(max(timeout_ms, 1) / 1000)
        try:
            s.connect(path)
        except OSError as ex:                 # отсутствие сервера и запрет доступа — разные состояния
            s.close()
            if ex.errno in (errno.EACCES, errno.EPERM):
                raise
            return None
        s.settimeout(None)
        return cls(s)

    def write(self, data):
        self.sock.settimeout(1.0)
        self.sock.sendall(data)
        self.sock.settimeout(None)

    def read(self, wait):
        import select
        r, _w, _x = select.select([self.sock], [], [], wait)
        if not r:
            return None
        return self.sock.recv(65536)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class _PipeConn:
    """Клиент именованного канала Windows (kernel32 через ctypes). Канал Qt создаётся с буферами по 8 КБ и в
    байтовом режиме: запись короткой команды не ждёт сервер; чтение - PeekNamedPipe с опросом, без зависания на
    ReadFile, если программа не отвечает."""
    _k = None
    GENERIC_RW, OPEN_EXISTING = 0x80000000 | 0x40000000, 3
    ERROR_PIPE_BUSY, ERROR_BROKEN_PIPE = 231, 109

    def __init__(self, h):
        self.h = h

    @classmethod
    def _kernel(cls):
        if cls._k is None:
            import ctypes
            from ctypes import wintypes as W
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
            k.CreateFileW.restype = W.HANDLE
            k.WaitNamedPipeW.argtypes = [W.LPCWSTR, W.DWORD]
            k.WaitNamedPipeW.restype = W.BOOL
            k.WriteFile.argtypes = [W.HANDLE, ctypes.c_char_p, W.DWORD, ctypes.POINTER(W.DWORD), ctypes.c_void_p]
            k.WriteFile.restype = W.BOOL
            k.ReadFile.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, ctypes.POINTER(W.DWORD), ctypes.c_void_p]
            k.ReadFile.restype = W.BOOL
            k.PeekNamedPipe.argtypes = [W.HANDLE, ctypes.c_void_p, W.DWORD, ctypes.c_void_p,
                                        ctypes.POINTER(W.DWORD), ctypes.c_void_p]
            k.PeekNamedPipe.restype = W.BOOL
            k.CloseHandle.argtypes = [W.HANDLE]
            k.CloseHandle.restype = W.BOOL
            cls._k = (ctypes, W, k, W.HANDLE(-1).value)
        return cls._k

    @classmethod
    def open(cls, path, timeout_ms):
        ctypes, _W, k, invalid = cls._kernel()
        deadline = time.monotonic() + timeout_ms / 1000
        while True:
            h = k.CreateFileW(path, cls.GENERIC_RW, 0, None, cls.OPEN_EXISTING, 0, None)
            if h not in (None, invalid):
                return cls(h)
            if ctypes.get_last_error() != cls.ERROR_PIPE_BUSY:   # нет канала - программа не запущена
                return None
            left = int((deadline - time.monotonic()) * 1000)     # все экземпляры канала заняты - ждать, как Qt
            if left <= 0:
                return None
            k.WaitNamedPipeW(path, max(left, 1))

    def write(self, data):
        ctypes, W, k, _inv = self._kernel()
        done = W.DWORD(0)
        while data:
            if not k.WriteFile(self.h, data, len(data), ctypes.byref(done), None):
                raise ctypes.WinError(ctypes.get_last_error())
            data = data[done.value:]

    def _available(self):
        ctypes, W, k, _inv = self._kernel()
        n = W.DWORD(0)
        if not k.PeekNamedPipe(self.h, None, 0, None, ctypes.byref(n), None):
            return -1                          # ERROR_BROKEN_PIPE и др.: сервер закрыл канал
        return n.value

    def read(self, wait):
        ctypes, W, k, _inv = self._kernel()
        end = time.monotonic() + wait
        while True:
            n = self._available()
            if n < 0:
                return b""
            if n > 0:
                buf = ctypes.create_string_buffer(n)
                got = W.DWORD(0)
                if not k.ReadFile(self.h, buf, n, ctypes.byref(got), None):
                    return b""
                return buf.raw[:got.value]
            if time.monotonic() >= end:
                return None
            time.sleep(0.01)

    def close(self):
        _c, _W, k, _inv = self._kernel()
        k.CloseHandle(self.h)


def _parse(reply):
    """Ответ новой версии — JSON; прежние версии на любую команду отвечают «ok» (и показывают окно)."""
    if reply is None:
        return None
    try:
        d = json.loads(reply)
        return d if isinstance(d, dict) else {"reply": reply}
    except ValueError:
        return {"reply": reply.strip(), "old_version": True}


def processes():
    """Процессы CourtMonitor.exe (Windows): номер процесса и занятая память. Сервер инструментов — тоже процесс
    CourtMonitor.exe (с ключом --mcp), поэтому их число на один больше числа окон программы."""
    if os.name != "nt":
        return []
    try:
        # CourtMonitor.exe - запускатель или одиночный exe старой схемы; CourtMonitor-<vid>.exe - процесс версии
        raw = subprocess.run(["tasklist", "/FI", "IMAGENAME eq CourtMonitor*", "/FO", "CSV", "/NH"],
                             capture_output=True, timeout=15,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    out = _console_text(raw)
    rows = []
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) >= 5 and parts[0].lower().startswith("courtmonitor") and \
                not parts[0].lower().startswith("courtmonitorsetup"):          # установщик - не процесс программы
            rows.append({"pid": int(parts[1]) if parts[1].isdigit() else parts[1], "image": parts[0],
                         "memory": parts[4].strip('"').replace("\xa0", " ").replace(" ", " ")})
    return rows


def _console_text(raw: bytes) -> str:
    """Вывод консольной программы Windows (tasklist) — в кодировке OEM (cp866), а не ANSI (cp1251): при чтении
    как ANSI «КБ» превращается в «ЉЃ», а неразрывный пробел-разделитель тысяч — в «я»."""
    if isinstance(raw, str):
        return raw
    best, score = None, -1
    for enc in ("oem", "cp866"):       # кодировка OEM системы; на русской Windows это cp866
        try:
            text = raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
        n = sum(1 for ch in text if "Ѐ" <= ch <= "ӿ")
        if n > score:
            best, score = text, n
    return best if best is not None else raw.decode("utf-8", "replace")


def _latest(db):
    from . import updater
    try:
        info = updater.latest(db.get_setting("gh_token", "") if db is not None else "")
        return {"version": info["version"], "build": info["build"], "notes": (info["notes"] or "").split("\n")[0][:300]}
    except Exception as ex:  # noqa — нет связи с GitHub и т.п.: состояние выдаётся и без сведений о выпуске
        return {"error": str(ex)}


def browser_status():
    """Исполнитель работы с сайтами: ego lite (основной) или окно Chrome программы, и отвечает ли он."""
    from . import cdp, ego
    eng = cdp.engine()
    r = {"engine": eng, "configured": cdp.configured_engine(), "ego_cli": ego.cli_path() or ""}
    try:
        r["running"] = cdp.Chrome().running()
        if eng == "ego" and r["running"]:
            r["space"] = ego.SPACE
    except Exception as ex:  # noqa
        r["error"] = str(ex)
    if r["configured"] == "ego" and eng != "ego":
        r["note"] = "выбран ego lite, но команда ego-browser не найдена - работа идёт в окне Chrome"
    return r


def _launcher():
    from .paths import launcher_path
    return str(launcher_path())


def status(db=None, check_latest=True):
    from . import __version__, updater
    channel_error = None
    try:
        gui = _parse(send("status"))
    except OSError as ex:
        gui = None
        channel_error = f"Локальный канал недоступен (код {ex.errno})."
    out = {"running": None if channel_error else gui is not None,
           "program": gui,
           "tools_server": {"version": __version__, "build": updater.current_build(), "pid": os.getpid(),
                            "file": sys.executable, "launcher": _launcher()},
           "processes": processes()}
    if channel_error:
        out["channel_error"] = channel_error
    if check_latest:
        out["latest_release"] = _latest(db)
        lr, prog = out["latest_release"], gui or {}
        if "build" in lr and prog.get("build"):
            out["update_available"] = lr["build"] > int(prog["build"])
    if gui and gui.get("build") and gui.get("build") != out["tools_server"]["build"]:
        out["note"] = ("Сервер инструментов Claude работает в прежней версии: он запущен Claude Desktop и обновится "
                       "после полного перезапуска Claude Desktop (значок в трее → Выход). Программа при этом "
                       "работает в своей версии.")
    if gui and gui.get("old_version"):
        out["note"] = ("Запущенная версия программы не поддерживает команды состояния и обновления (до 0.62.0) — "
                       "обновите её один раз вручную: Настройки → «Проверить обновления».")
    out["browser"] = browser_status()
    return out


def start():
    """Запустить программу, если она не запущена (повторный запуск лишь покажет окно)."""
    from . import selfproc
    if send("status") is not None:
        return {"started": False, "message": "Программа уже запущена."}
    selfproc.spawn(selfproc.self_args())
    for _ in range(40):                      # до ~20 с: распаковка программы в одном файле занимает время
        time.sleep(0.5)
        if send("status", 1500) is not None:
            return {"started": True, "message": "Программа запущена."}
    return {"started": True, "message": "Команда запуска отдана; программа ещё не откликнулась — проверьте "
                                        "состояние через минуту (app_status)."}


def command(cmd):
    """update / restart / show: передать команду запущенной программе."""
    reply = _parse(send(cmd))
    if reply is None:
        return {"ok": False, "message": "Программа не запущена. Запустите её (app_start) и повторите."}
    if reply.get("old_version"):
        return {"ok": False, "message": "Запущенная версия программы не принимает эту команду (до 0.62.0): "
                                        "обновите её один раз вручную (Настройки → «Проверить обновления»)."}
    return dict(reply, ok=True)


def rollback(restart=True):
    """Откат на предыдущую версию (новая раскладка): current := previous после проверки манифеста предыдущей версии
    (SHA256 всех файлов) и совместимости схемы базы; перед переключением - резервная копия базы. Версия, с которой
    выполнен откат, не ставится автообновлением снова (до следующего выпуска). Запущенное окно перезапускается
    (через запускатель - уже предыдущая версия); серверы Claude Desktop переходят на неё после перезапуска
    Claude Desktop. Возвращает словарь для ответа (ok, message, from, to)."""
    from .build_config import COMMERCIAL_BUILD
    if COMMERCIAL_BUILD:
        return {"ok": False, "message": "Откат коммерческой версии требует подписанного канала обновлений."}
    from . import layout, updater
    root = layout.version_root() if layout.versioned() else layout.default_root()
    if not layout.read_pointer(root):
        return {"ok": False, "message": "Откат возможен только в новой раскладке (%LOCALAPPDATA%\\CourtMonitor): "
                                        "на этом компьютере она не установлена."}
    try:
        cur, prev = layout.rollback(root, checks=updater.ROLLBACK_CHECKS)
    except (layout.LayoutError, OSError) as ex:
        return {"ok": False, "message": f"Откат не выполнен: {ex}"}
    updater._journal(f"Откат программы: версия {cur} -> {prev}")
    out = {"ok": True, "from": cur, "to": prev,
           "message": f"Выполнен откат на версию {prev}. Версия {cur} не будет установлена автоматически повторно. "
                      "Серверы Claude Desktop перейдут на предыдущую версию после полного перезапуска Claude Desktop "
                      "(значок в трее -> Выход)."}
    if restart:
        try:
            reply = _parse(send("restart"))
        except Exception:  # noqa - нет Qt или канала: откат уже выполнен
            reply = None
        out["window"] = "перезапускается" if reply and not reply.get("old_version") else "не запущено"
    return out
