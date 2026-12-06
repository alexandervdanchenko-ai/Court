"""Управление запущенной программой из сервера инструментов Claude (MCP): состояние, обновление, перезапуск, запуск.

Claude работает с компьютером пользователя через Claude Desktop и не всегда может нажимать кнопки в окне программы
(окна браузеров перехватывают передний план, связь бывает неустойчивой). Поэтому сервер инструментов передаёт команды
запущенной программе по её локальному каналу (тот же канал, через который повторный запуск показывает окно):

    status  — ответ JSON: версия и сборка запущенной программы, процесс, файл, состояние обновления;
    update  — проверить выпуски на GitHub и установить новую версию (загрузка, проверка подписи сборки и
              контрольной суммы, установка и перезапуск — тем же путём, что и автоматическое обновление);
    restart — перезапустить программу;
    show    — показать окно.

Набор команд закрытый: произвольные команды Windows через этот канал не выполняются. Канал локальный (именованный
канал Windows текущего пользователя) и из сети недоступен.
"""
import getpass
import json
import os
import subprocess
import sys
import time

PIPE_NAME = f"CourtMonitor-{getpass.getuser()}"
COMMANDS = ("status", "update", "restart", "show")
_APP = []


def _qt():
    """Ожидающие методы QLocalSocket работают и без цикла событий, но объект приложения Qt должен существовать."""
    from PySide6.QtCore import QCoreApplication
    if QCoreApplication.instance() is None:
        _APP.append(QCoreApplication([]))


def send(cmd: str, timeout_ms=4000):
    """Отправить команду запущенной программе. Возвращает текст ответа или None, если программа не запущена."""
    if cmd not in COMMANDS:
        raise ValueError(f"Неизвестная команда: {cmd}")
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
    gui = _parse(send("status"))
    out = {"running": gui is not None,
           "program": gui,
           "tools_server": {"version": __version__, "build": updater.current_build(), "pid": os.getpid(),
                            "file": sys.executable, "launcher": _launcher()},
           "processes": processes()}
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
