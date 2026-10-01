"""Проверка и установка обновлений из выпусков (Releases) репозитория на GitHub.

Работающий файл .exe в Windows нельзя перезаписать, но можно переименовать: текущий файл переименовывается
в CourtMonitor.old.exe, новый сохраняется под прежним именем, программа перезапускается, старый файл
удаляется при следующем запуске. Данные (база, папки дел) при обновлении не затрагиваются."""
import os
import re
import subprocess
import sys
from pathlib import Path

import requests

REPO = "alexandervdanchenko-ai/Court"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "CourtMonitor.exe"


class UpdateError(Exception):
    pass


def current_build() -> int:
    try:
        from ._build import BUILD
        return int(BUILD)
    except Exception:  # noqa — при запуске из исходного кода номера сборки нет
        return 0


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _headers(token, binary=False):
    h = {"Accept": "application/octet-stream" if binary else "application/vnd.github+json",
         "User-Agent": "CourtMonitor-updater"}
    if token:
        h["Authorization"] = f"Bearer {token.strip()}"
    return h


def latest(token=""):
    """Сведения о последнем выпуске: {'tag', 'build', 'version', 'notes', 'asset_url', 'download_url', 'size'}."""
    try:
        r = requests.get(API, headers=_headers(token), timeout=(10, 30))
    except requests.RequestException as e:
        raise UpdateError(f"Нет связи с GitHub: {e}")
    if r.status_code in (403, 404) and not token:
        raise UpdateError("Выпуски не найдены. Репозиторий программы закрытый: укажите в настройках токен GitHub "
                          "для обновлений либо сделайте репозиторий открытым (см. справку в настройках).")
    if r.status_code == 403:
        raise UpdateError("GitHub временно ограничил число запросов или токен не даёт доступа к выпускам; повторите позже.")
    if r.status_code == 401:
        raise UpdateError("GitHub не принял токен для обновлений (истёк срок или токен отозван).")
    if r.status_code != 200:
        raise UpdateError(f"GitHub ответил кодом {r.status_code}.")
    d = r.json()
    tag = d.get("tag_name", "")
    m = re.search(r"build(\d+)", tag)
    asset = next((a for a in d.get("assets", []) if a.get("name") == ASSET), None)
    if not asset:
        raise UpdateError("В последнем выпуске нет файла программы.")
    return {"tag": tag, "build": int(m.group(1)) if m else 0,
            "version": re.sub(r"^v|-build\d+$", "", tag), "notes": d.get("body") or "",
            "asset_url": asset["url"], "download_url": asset.get("browser_download_url"), "size": asset.get("size", 0)}


def download(info, token="", progress=lambda done, total: None) -> Path:
    """Загружает новую версию рядом с работающим файлом (CourtMonitor.new.exe)."""
    target = Path(sys.executable).with_name("CourtMonitor.new.exe") if is_frozen() else Path.cwd() / "CourtMonitor.new.exe"
    url, headers = (info["asset_url"], _headers(token, binary=True)) if token else (info["download_url"], _headers("", True))
    try:
        with requests.get(url, headers=headers, stream=True, timeout=(10, 120)) as r:
            if r.status_code != 200:
                raise UpdateError(f"Загрузка не удалась: код {r.status_code}.")
            total, done = int(r.headers.get("Content-Length") or info.get("size") or 0), 0
            with open(target, "wb") as f:
                for chunk in r.iter_content(256 * 1024):
                    f.write(chunk)
                    done += len(chunk)
                    progress(done, total)
    except requests.RequestException as e:
        raise UpdateError(f"Загрузка прервалась: {e}")
    if target.stat().st_size < 1_000_000 or target.read_bytes()[:2] != b"MZ":
        target.unlink(missing_ok=True)
        raise UpdateError("Загруженный файл повреждён; попробуйте ещё раз.")
    return target


def install_and_restart(new_file: Path, extra_args=()):
    """Подменяет файл программы и запускает новую версию (текущая после этого должна завершиться)."""
    if not is_frozen():
        raise UpdateError("Установка обновления возможна только из собранной программы (CourtMonitor.exe).")
    cur = Path(sys.executable)
    old = cur.with_name("CourtMonitor.old.exe")
    try:
        if old.exists():
            old.unlink()
    except OSError:
        # прежний файл ещё занят (например, его запустил Claude Desktop как сервер инструментов) — другое имя
        import time
        old = cur.with_name(f"CourtMonitor.old-{int(time.time())}.exe")
    try:
        cur.rename(old)
        new_file.rename(cur)
    except OSError as e:
        raise UpdateError(f"Не удалось заменить файл программы (возможно, нет прав на запись в папку): {e}")
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([str(cur), "--after-update", *extra_args], close_fds=True, creationflags=flags)


def cleanup_old():
    """При запуске: удалить файл предыдущей версии, оставшийся после обновления."""
    if is_frozen():
        here = Path(sys.executable).parent
        for p in [here / "CourtMonitor.new.exe"] + list(here.glob("CourtMonitor.old*.exe")):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
