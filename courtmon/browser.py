"""Открытие ссылок в браузере. По умолчанию — Google Chrome (если установлен), иначе — браузер Windows
по умолчанию. Выбор и путь к браузеру задаются в настройках."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

CHOICES = {"chrome": "Google Chrome", "edge": "Microsoft Edge", "firefox": "Mozilla Firefox",
           "yandex": "Яндекс Браузер", "system": "Браузер Windows по умолчанию", "custom": "Другой (указать путь)"}


def _env(name):
    return os.environ.get(name, "")


def _candidates(kind):
    pf, pf86, local = _env("ProgramFiles"), _env("ProgramFiles(x86)"), _env("LOCALAPPDATA")
    rel = {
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
    exe = {"chrome": "chrome.exe", "edge": "msedge.exe", "firefox": "firefox.exe", "yandex": "browser.exe"}.get(kind)
    if not exe:
        return None
    p = _from_registry(exe)
    if p:
        return p
    for c in _candidates(kind):
        if c.exists():
            return str(c)
    return shutil.which({"chrome": "google-chrome"}.get(kind, exe))


def resolve(db):
    """(путь к браузеру или None, описание) по настройкам."""
    kind = db.get_setting("browser", "chrome") if db else "chrome"
    if kind == "system":
        return None, CHOICES["system"]
    if kind == "custom":
        path = (db.get_setting("browser_path", "") or "").strip().strip('"')
        return (path if path and Path(path).exists() else None), path or "путь не указан"
    path = find(kind)
    return path, CHOICES.get(kind, kind)


def open_url(url, db=None):
    """Открывает ссылку в выбранном браузере (новой вкладкой); если браузер не найден — в браузере по умолчанию."""
    if not url:
        return False
    path, _ = resolve(db)
    if path:
        try:
            flags = 0x00000008 if os.name == "nt" else 0     # DETACHED_PROCESS
            subprocess.Popen([path, url], close_fds=True, creationflags=flags)
            return True
        except OSError:
            pass
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    return QDesktopServices.openUrl(QUrl(url))
