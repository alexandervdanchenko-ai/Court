"""Запуск новой копии программы и защита от удаления временной папки распаковки (сборка PyInstaller «один файл»).

Программа в одном файле при запуске распаковывает библиотеки и сертификаты во временную папку
(%TEMP%\\_MEIxxxxx) и удаляет её при завершении. Копия, запущенная из программы (перезапуск, установка
обновления), без особой отметки наследует папку запустившего процесса — и теряет её, когда тот завершается:
тогда соединения с Telegram, GitHub и сайтами перестают работать («Could not find a suitable TLS CA certificate
bundle»). Поэтому:
- новая копия запускается с PYINSTALLER_RESET_ENVIRONMENT=1 — распаковывается в собственную папку;
- сертификаты удостоверяющих центров копируются в папку данных программы и используются оттуда;
- если временная папка всё же исчезла (например, её удалила очистка диска Windows), программа перезапускается.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

DETACHED = 0x00000008 | 0x00000200 if os.name == "nt" else 0   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def frozen():
    return bool(getattr(sys, "frozen", False))


def child_env(env=None):
    """Окружение для независимой копии программы: без признаков распаковки текущего процесса."""
    env = dict(os.environ if env is None else env)
    for k in list(env):
        if k.startswith("_PYI_") or k in ("_MEIPASS2", "_PYI_APPLICATION_HOME_DIR", "_PYI_PARENT_PROCESS_LEVEL"):
            env.pop(k, None)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    env.pop("COURTMON_LAUNCHER", None)     # признак ставит только запускатель (courtmon/layout.py)
    return env


def spawn(args):
    """Запустить независимую копию программы (перезапуск, после обновления)."""
    return subprocess.Popen(list(args), close_fds=True, creationflags=DETACHED, env=child_env())


def self_args(extra=()):
    """Команда запуска новой копии: в сборке - постоянный путь (в новой раскладке - запускатель, он выберет
    активную версию); из исходников - интерпретатор и main.py."""
    if frozen():
        from .paths import launcher_path
        return [str(launcher_path()), *extra]
    return [sys.executable, os.path.abspath(sys.argv[0]), *extra]


def unpack_dir():
    """Временная папка распаковки сборки «один файл»; None - из исходников и в сборке --onedir (библиотеки лежат
    в папке версии рядом с exe, временной распаковки нет)."""
    if not frozen() or not getattr(sys, "_MEIPASS", None):
        return None
    d = Path(sys._MEIPASS)
    try:
        if d.resolve().parent == Path(sys.executable).resolve().parent or d.resolve() == Path(sys.executable).resolve().parent:
            return None
    except OSError:
        pass
    return d


def unpack_ok():
    """False — временная папка распаковки программы исчезла (нужен перезапуск)."""
    d = unpack_dir()
    return d is None or d.exists()


def persist_certs(home=None):
    """Сертификаты удостоверяющих центров — в папке данных программы (не во временной папке)."""
    try:
        import certifi
        src = Path(certifi.where())
    except Exception:  # noqa
        return None
    if not frozen() and home is None:
        return str(src)
    if home is None:
        from .paths import app_dir
        home = app_dir()
    dst = Path(home) / "certs" / "cacert.pem"
    try:
        if src.exists() and (not dst.exists() or dst.stat().st_size != src.stat().st_size):
            dst.parent.mkdir(parents=True, exist_ok=True)
            tmp = dst.with_suffix(".tmp")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
    except OSError:
        pass
    if not dst.exists():
        return str(src)
    path = str(dst)
    os.environ["REQUESTS_CA_BUNDLE"] = path
    os.environ["SSL_CERT_FILE"] = path
    try:
        certifi.where = lambda: path
        import requests.adapters
        import requests.utils
        requests.utils.DEFAULT_CA_BUNDLE_PATH = path
        requests.adapters.DEFAULT_CA_BUNDLE_PATH = path
    except Exception:  # noqa
        pass
    return path
