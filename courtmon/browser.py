"""Открытие ссылок в браузере. По умолчанию (с 0.67.2) - браузер ego lite, если установлен, затем Google Chrome,
иначе - браузер Windows по умолчанию. Выбор и путь к браузеру задаются в настройках."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

CHOICES = {"ego": "ego lite", "chrome": "Google Chrome", "edge": "Microsoft Edge", "firefox": "Mozilla Firefox",
           "yandex": "Яндекс Браузер", "system": ("Браузер macOS по умолчанию" if sys.platform == "darwin" else "Браузер Windows по умолчанию"), "custom": "Другой (указать путь)"}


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


# Standard system bundles only; no PATH search or speculative names on macOS.
_DARWIN_BUNDLES = {
    "chrome": ("Google Chrome.app", "Google Chrome"),
    "edge": ("Microsoft Edge.app", "Microsoft Edge"),
    "firefox": ("Firefox.app", "firefox"),
}


def _find_darwin(kind, applications=Path("/Applications")):
    """Discover an executable at a known path, not validate its publisher.

    Keep nonstandard locations and aliases out of automatic discovery. This
    check neither opens a bundle nor proves code-signing or runtime support.
    """
    info = _DARWIN_BUNDLES.get(kind)
    if info is None:
        return None
    bundle, executable = info
    candidate = applications / bundle / "Contents" / "MacOS" / executable
    try:
        # Refuse symlinks in the path, including a substituted bundle root.
        if (candidate.resolve(strict=True) == candidate.absolute()
                and candidate.is_file() and os.access(candidate, os.X_OK)):
            return str(candidate)
    except (OSError, RuntimeError):
        pass
    return None


def find(kind):
    """Путь к исполняемому файлу браузера или None."""
    if sys.platform == "darwin":
        return _find_darwin(kind)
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
        if sys.platform == "darwin":
            # A user-selected .app directory is not an executable.
            try:
                valid = bool(path and Path(path).is_absolute() and Path(path).is_file() and os.access(path, os.X_OK))
            except (OSError, ValueError):
                valid = False
        else:
            valid = bool(path and Path(path).exists())
        return (path if valid else None), path or "путь не указан"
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
        return QDesktopServices.openUrl(q)
    if allow_local and q.isLocalFile():
        local = q.toLocalFile()
        if q.host() or local.startswith(("//", "\\\\")):
            return False                                      # сетевой путь (\\сервер\папка) не открывается
        from .monitor import DOC_EXT
        if Path(local).suffix.lower() not in DOC_EXT | {".md", ".ics", ".eml", ".msg"}:
            return False                                      # только документы, не программы и ярлыки
        return QDesktopServices.openUrl(q)
    return False
