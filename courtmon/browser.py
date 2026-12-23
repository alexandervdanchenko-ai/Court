"""Открытие ссылок в браузере. По умолчанию (с 0.67.2) - браузер ego lite, если установлен, затем Google Chrome,
иначе - браузер Windows по умолчанию. Выбор и путь к браузеру задаются в настройках."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

CHOICES = {"ego": "ego lite", "chrome": "Google Chrome", "edge": "Microsoft Edge", "firefox": "Mozilla Firefox",
           "yandex": "Яндекс Браузер", "system": "Браузер Windows по умолчанию", "custom": "Другой (указать путь)"}


def _env(name):
    return os.environ.get(name, "")


def _candidates(kind):
    pf, pf86, local = _env("ProgramFiles"), _env("ProgramFiles(x86)"), _env("LOCALAPPDATA")
    rel = {
        "ego": [r"Citro Labs\ego lite\Application\ego.exe"],
        "chrome": [r"Google\Chrome\Application\chrome.exe"],
        "edge": [r"Microsoft\Edge\Application\msedge.exe"],
        "firefox": [r"Mozilla Firefox\firefox.exe"],
        "yandex": [r"Yandex\YandexBrowser\Application\browser.exe"],
    }.get(kind, [])
    out = []
    for base in (pf, pf86, local):
        for r in rel:
            if base:
                out.append(Path(base) / r)
    return out


def _from_registry(exe):
    """Путь из реестра Windows (App Paths) — надёжный способ найти установленный браузер."""
    if sys.platform != "win32":
        return None
    import winreg
    key = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, key) as k:
                val, _ = winreg.QueryValueEx(k, None)
                if val and Path(val).exists():
                    return val
        except OSError:
            continue
    return None


def find(kind):
    """Путь к исполняемому файлу браузера или None."""
    exe = {"ego": "ego.exe", "chrome": "chrome.exe", "edge": "msedge.exe", "firefox": "firefox.exe", "yandex": "browser.exe"}.get(kind)
    if not exe:
        return None
    p = _from_registry(exe)
    if p:
        return p
    for c in _candidates(kind):
        if c.exists():
            return str(c)
    if kind == "ego":
        return None                         # ego.exe ищется только в папке установки (не путать с другими ego)
    return shutil.which({"chrome": "google-chrome"}.get(kind, exe))


def resolve(db):
    """(путь к браузеру или None, описание) по настройкам."""
    kind = db.get_setting("browser", "ego") if db else "ego"
    if kind == "system":
        return None, CHOICES["system"]
    if kind == "custom":
        path = (db.get_setting("browser_path", "") or "").strip().strip('"')
        return (path if path and Path(path).exists() else None), path or "путь не указан"
    path = find(kind)
    if not path and kind == "ego":          # ego не установлен - как раньше, Chrome
        path = find("chrome")
        return path, CHOICES["chrome"]
    return path, CHOICES.get(kind, kind)


def is_web(url) -> bool:
    u = (url or "").strip().lower()
    return u.startswith(("http://", "https://"))


def with_scheme(url) -> str:
    """Адрес, введённый без протокола («mos-gorsud.ru/…»), дополняется https://."""
    import re
    u = (url or "").strip()
    if u and not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", u) and re.match(r"^[\w.-]+\.[a-zа-яё]{2,}(/|$)", u, re.I):
        return "https://" + u
    return u


def open_url(url, db=None):
    """Открывает веб-ссылку в выбранном браузере (новой вкладкой); если браузер не найден — в браузере по умолчанию.
    Открываются только адреса http(s): иначе адрес из сведений сайта мог бы быть принят браузером за ключ запуска
    («--…») или открыть локальную программу."""
    url = with_scheme(url)
    if not is_web(url):
        return False
    from . import pilot_courts as PC
    if PC.enabled():
        from .build_config import DEFAULT_SERVER
        from urllib.parse import urlsplit
        try:
            u,local=urlsplit(url),urlsplit(DEFAULT_SERVER)
            allowed=(u.scheme,u.netloc)==(local.scheme,local.netloc) and local.hostname=="127.0.0.1"
        except ValueError:
            allowed=False
        if not allowed:
            try:
                from PySide6.QtCore import QThread
                from PySide6.QtWidgets import QApplication,QMessageBox
                app=QApplication.instance()
                if app is not None and QThread.currentThread()==app.thread():
                    QMessageBox.information(None,"ПИЛОТ","Внешний браузер отключён в локальном пилоте.")
            except Exception:
                pass
            return False
    path, _ = resolve(db)
    if path:
        try:
            flags = 0x00000008 if os.name == "nt" else 0     # DETACHED_PROCESS
            subprocess.Popen([path, "--", url] if _accepts_dashdash(path) else [path, url],
                             close_fds=True, creationflags=flags)
            return True
        except OSError:
            pass
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl(url))


def _accepts_dashdash(path):
    """Браузеры на основе Chromium понимают «--» как конец ключей запуска (дополнительная защита)."""
    name = str(path).replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name in ("chrome.exe", "msedge.exe", "browser.exe", "ego.exe", "google-chrome", "chromium", "chrome")


def open_link(url, db=None, allow_local=True):
    """Безопасное открытие ссылки из окна программы (QUrl или строка): веб-адрес — в браузере; mailto:/tel: —
    стандартным приложением; локальный файл — только документ на этом компьютере (не сетевой путь и не программа)."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    q = url if isinstance(url, QUrl) else QUrl(str(url or ""))
    scheme = q.scheme().lower()
    if scheme in ("http", "https"):
        return open_url(q.toString(), db)
    if scheme in ("mailto", "tel"):
        from . import pilot_courts as PC
        if PC.enabled():
            return False
        return QDesktopServices.openUrl(q)
    if allow_local and q.isLocalFile():
        local = q.toLocalFile()
        if q.host() or local.startswith(("//", "\\\\")):
            return False                                      # сетевой путь (\\сервер\папка) не открывается
        from . import pilot_courts as PC
        try:
            local=PC.local_file(local)
        except PC.PilotError:
            return False
        from .monitor import DOC_EXT
        if Path(local).suffix.lower() not in DOC_EXT | {".md", ".ics", ".eml", ".msg"}:
            return False                                      # только документы, не программы и ярлыки
        return QDesktopServices.openUrl(q)
    return False
