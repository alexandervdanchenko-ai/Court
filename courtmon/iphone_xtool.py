"""Установка приложения «Мониторинг дел» на iPhone прямо из программы - через xtool (github.com/xtool-org/xtool).

Порядок: свежий CourtMobile.ipa берётся из последнего выпуска ios-buildN репозитория (его собирает GitHub Actions,
файл проверяется по загрузчику и контрольной сумме, как обновление программы), затем запускается установщик
tools/iphone/ustanovka-iphone.ps1 с правами администратора. Установщик готовит WSL (Ubuntu), usbipd-win и xtool,
передаёт iPhone по USB в WSL, выполняет сопряжение, вход Apple ID (один раз) и подписывает и устанавливает .ipa.
Sideloadly, iTunes и Mac не нужны. Бесплатная подпись Apple действует 7 дней - затем установку повторяют.
"""
import hashlib
import shutil
import sys
from pathlib import Path

import requests

from . import updater

IPA = "CourtMobile.ipa"
TAG_PREFIX = "ios-build"
RELEASES = f"https://api.github.com/repos/{updater.REPO}/releases?per_page=40"
SCRIPTS = ("ustanovka-iphone.ps1", "wsl-xtool.sh")


class IphoneError(Exception):
    pass


def latest_ipa(token="") -> dict:
    """Последняя сборка приложения для iPhone: {'tag', 'build', 'asset_url', 'download_url', 'sha256', 'size'}."""
    try:
        r = requests.get(RELEASES, headers=updater._headers(token), timeout=(10, 30))
    except requests.RequestException as e:
        raise IphoneError(f"Нет связи с GitHub: {e}")
    if r.status_code in (401, 403, 404):
        raise IphoneError("GitHub не дал доступа к выпускам. Укажите токен GitHub в настройках "
                          "(раздел «Обновления») - тот же, что для обновления программы.")
    if r.status_code != 200:
        raise IphoneError(f"GitHub ответил кодом {r.status_code}.")
    best = None
    for rel in r.json() or []:
        tag = rel.get("tag_name") or ""
        if not tag.startswith(TAG_PREFIX) or rel.get("draft"):
            continue
        try:
            build = int(tag[len(TAG_PREFIX):])
        except ValueError:
            continue
        asset = next((a for a in rel.get("assets") or [] if a.get("name") == IPA), None)
        if not asset or (asset.get("uploader") or {}).get("login") != updater.PUBLISHER:
            continue               # файл загружен не сборкой GitHub Actions - не устанавливается
        digest = (asset.get("digest") or "").lower()
        if not digest.startswith("sha256:"):
            continue
        if best is None or build > best["build"]:
            best = {"tag": tag, "build": build, "sha256": digest.split(":", 1)[1],
                    "asset_url": asset["url"], "download_url": asset.get("browser_download_url"),
                    "size": asset.get("size", 0)}
    if best is None:
        raise IphoneError("В выпусках репозитория нет сборки приложения для iPhone (ios-buildN).")
    return best


def work_dir() -> Path:
    d = updater.updates_dir() / "iphone"
    d.mkdir(parents=True, exist_ok=True)
    return d


def download_ipa(info, token="", progress=lambda done, total: None) -> Path:
    """Загружает CourtMobile.ipa в локальную папку и проверяет контрольную сумму."""
    target = work_dir() / IPA
    part = target.with_suffix(".part")
    url, headers = ((info["asset_url"], updater._headers(token, binary=True)) if token
                    else (info["download_url"], updater._headers("", True)))
    h = hashlib.sha256()
    try:
        with requests.get(url, headers=headers, stream=True, timeout=(10, 120)) as r:
            if r.status_code != 200:
                raise IphoneError(f"Загрузка не удалась: код {r.status_code}.")
            total, done = int(r.headers.get("Content-Length") or info.get("size") or 0), 0
            with open(part, "wb") as f:
                for chunk in r.iter_content(256 * 1024):
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    progress(done, total)
    except requests.RequestException as e:
        part.unlink(missing_ok=True)
        raise IphoneError(f"Загрузка прервалась: {e}")
    if part.stat().st_size < 200_000 or part.read_bytes()[:2] != b"PK":
        part.unlink(missing_ok=True)
        raise IphoneError("Загруженный файл приложения повреждён; попробуйте ещё раз.")
    if h.hexdigest() != (info.get("sha256") or "").lower():
        part.unlink(missing_ok=True)
        raise IphoneError("Контрольная сумма загруженного файла не совпадает с опубликованной - файл не установлен.")
    part.replace(target)
    return target


def scripts_source() -> Path:
    """Папка со скриптами установки: внутри CourtMonitor.exe (PyInstaller) или в исходниках."""
    base = Path(getattr(sys, "_MEIPASS", "") or Path(__file__).resolve().parent.parent)
    return base / "tools" / "iphone"


def stage_scripts(dest: Path = None) -> Path:
    """Копирует установщик в локальную папку; скрипт Linux - строго с переводами строк LF. Возвращает путь к .ps1."""
    dest = dest or work_dir()
    src = scripts_source()
    for name in SCRIPTS:
        p = src / name
        if not p.exists():
            raise IphoneError(f"В составе программы нет файла установщика {name}.")
        if name.endswith(".sh"):
            (dest / name).write_bytes(p.read_bytes().replace(b"\r\n", b"\n"))
        else:
            shutil.copyfile(p, dest / name)
    return dest / SCRIPTS[0]


def _quote(s) -> str:
    return '"' + str(s).replace('"', '') + '"'


def launch(ps1: Path, ipa: Path, update_xtool=False) -> bool:
    """Запускает установщик в окне PowerShell с правами администратора (Windows покажет запрос UAC)."""
    if sys.platform != "win32":
        raise IphoneError("Установка на iPhone из программы доступна только в Windows.")
    params = f"-NoProfile -ExecutionPolicy Bypass -File {_quote(ps1)} -Ipa {_quote(ipa)}"
    if update_xtool:
        params += " -UpdateXtool"
    import ctypes
    rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "powershell.exe", params, str(ps1.parent), 1)
    return rc > 32           # 5 и меньше - пользователь отказал в запросе UAC или запуск невозможен
