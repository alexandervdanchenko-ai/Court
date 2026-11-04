"""Проверка и установка обновлений из выпусков (Releases) репозитория на GitHub.

Работающий файл .exe в Windows нельзя перезаписать, но можно переименовать: текущий файл переименовывается
в CourtMonitor.old.exe, новый сохраняется под прежним именем, программа перезапускается, старый файл
удаляется при следующем запуске. Данные (база, папки дел) при обновлении не затрагиваются."""
import os
import re
import sys
from pathlib import Path

import requests

REPO = "alexandervdanchenko-ai/Court"
# Файл программы в выпуске загружает только сборка GitHub Actions; файл, загруженный вручную (например, с
# украденным токеном), не устанавливается.
PUBLISHER = "github-actions[bot]"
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
    import time
    r = None
    for attempt in range(3):               # связь с GitHub бывает неустойчивой: три попытки с паузой
        try:
            r = requests.get(API, headers=_headers(token), timeout=(15, 30))
            break
        except requests.RequestException as e:
            if attempt == 2:
                raise UpdateError(f"Нет связи с GitHub (три попытки): {e}")
            time.sleep(3 + attempt * 3)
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
    uploader = (asset.get("uploader") or {}).get("login")
    if uploader != PUBLISHER:
        raise UpdateError(f"Файл программы в выпуске {tag} загружен не сборкой GitHub Actions ({uploader}) — "
                          "обновление не устанавливается. Проверьте выпуски репозитория.")
    digest = asset.get("digest") or ""
    if not digest.lower().startswith("sha256:"):
        raise UpdateError("GitHub не сообщил контрольную сумму файла программы — обновление не устанавливается; "
                          "повторите позже.")
    return {"tag": tag, "build": int(m.group(1)) if m else 0,
            "sha256": digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else "",
            "version": re.sub(r"^v|-build\d+$", "", tag), "notes": d.get("body") or "",
            "asset_url": asset["url"], "download_url": asset.get("browser_download_url"), "size": asset.get("size", 0)}


def updates_dir() -> Path:
    """Папка для загрузки обновлений: локальная папка Windows (не OneDrive). Файл рядом с программой в папке OneDrive
    может быть занят службой синхронизации или антивирусом (ошибка «Permission denied»)."""
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("TEMP") or os.environ.get("TMP")
    if not base:
        import tempfile
        base = tempfile.gettempdir()
    d = Path(base) / "CourtMonitor" / "updates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _target(info):
    """Свободное имя файла для загрузки (прежний файл может быть ещё занят)."""
    import time
    d = updates_dir()
    for p in d.glob("CourtMonitor-*.exe"):          # остатки прошлых загрузок
        try:
            p.unlink()
        except OSError:
            pass
    return d / f"CourtMonitor-{info.get('build', 'new')}-{int(time.time())}.exe"


def check_writable():
    """Папка программы должна быть доступна для записи: в «Program Files» без прав администратора файл программы
    заменить нельзя. Проверяется до загрузки, чтобы не скачивать обновление впустую."""
    if not is_frozen():
        return
    here = Path(sys.executable).parent
    probe = here / f".courtmon-write-test-{os.getpid()}"
    try:
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        pf = "program files" in str(here).lower()
        raise UpdateError(
            f"Нет прав на запись в папку программы ({here})."
            + (" Папка «Program Files» защищена Windows: перенесите папку с CourtMonitor.exe, например, в C:\\CourtMonitor "
               "и запускайте программу оттуда." if pf else " Перенесите программу в папку, доступную для записи, "
                                                         "например C:\\CourtMonitor."))


def download(info, token="", progress=lambda done, total: None) -> Path:
    """Загружает новую версию в локальную папку обновлений (не в папку программы)."""
    check_writable()
    target = _target(info)
    url, headers = (info["asset_url"], _headers(token, binary=True)) if token else (info["download_url"], _headers("", True))
    import hashlib
    h = hashlib.sha256()
    try:
        with requests.get(url, headers=headers, stream=True, timeout=(10, 120)) as r:
            if r.status_code != 200:
                raise UpdateError(f"Загрузка не удалась: код {r.status_code}.")
            total, done = int(r.headers.get("Content-Length") or info.get("size") or 0), 0
            with open(target, "wb") as f:
                for chunk in r.iter_content(256 * 1024):
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    progress(done, total)
    except requests.RequestException as e:
        raise UpdateError(f"Загрузка прервалась: {e}")
    except OSError as e:
        raise UpdateError(f"Не удалось сохранить загружаемый файл в {target.parent}: {e}")
    if target.stat().st_size < 1_000_000 or target.read_bytes()[:2] != b"MZ":
        target.unlink(missing_ok=True)
        raise UpdateError("Загруженный файл повреждён; попробуйте ещё раз.")
    want = (info.get("sha256") or "").lower()
    if h.hexdigest() != want:          # контрольная сумма, которую GitHub вычислил при публикации выпуска
        target.unlink(missing_ok=True)
        raise UpdateError("Контрольная сумма загруженного файла не совпадает с опубликованной — файл не установлен.")
    return target


def _retry(fn, attempts=8, pause=1.5):
    """Файл в папке OneDrive может быть ненадолго занят службой синхронизации — несколько попыток."""
    import time
    for i in range(attempts):
        try:
            return fn()
        except OSError:
            if i == attempts - 1:
                raise
            time.sleep(pause)


def launch_new(extra_args=()):
    """Запустить установленную (новую) версию программы; она распаковывается в свою папку."""
    from .selfproc import spawn
    spawn([sys.executable, "--after-update", *extra_args])   # путь прежний — на месте уже новая версия


def install_and_restart(new_file: Path, extra_args=(), launch=True):
    """Подменяет файл программы и запускает новую версию (текущая после этого должна завершиться).
    launch=False — только подменить файл (запуск — launch_new, см. MainWindow.handover)."""
    if not is_frozen():
        raise UpdateError("Установка обновления возможна только из собранной программы (CourtMonitor.exe).")
    import shutil
    import time
    cur = Path(sys.executable)
    old = cur.with_name("CourtMonitor.old.exe")
    try:
        if old.exists():
            old.unlink()
    except OSError:
        # прежний файл ещё занят (например, его запустил Claude Desktop как сервер инструментов) — другое имя
        old = cur.with_name(f"CourtMonitor.old-{int(time.time())}.exe")
    onedrive = "onedrive" in str(cur).lower()
    try:
        _retry(lambda: cur.rename(old))
    except OSError as e:
        raise UpdateError(f"Не удалось переименовать файл программы: {e}." + (
            " Программа находится в папке OneDrive — приостановите синхронизацию OneDrive на время обновления "
            "или перенесите CourtMonitor.exe в папку вне OneDrive (например, C:\\CourtMonitor)." if onedrive else
            " Проверьте права на запись в папку программы."))
    try:
        _retry(lambda: shutil.move(str(new_file), str(cur)))
    except OSError as e:
        try:
            old.rename(cur)                                   # вернуть прежнюю версию на место
        except OSError:
            pass
        raise UpdateError(f"Не удалось записать новую версию на место прежней: {e}")
    if launch:
        from .selfproc import spawn          # новая версия распаковывается в свою папку (не в папку этой копии)
        spawn([str(cur), "--after-update", *extra_args])


def cleanup_old():
    """При запуске: удалить файл предыдущей версии, оставшийся после обновления."""
    if is_frozen():
        here = Path(sys.executable).parent
        for p in [here / "CourtMonitor.new.exe"] + list(here.glob("CourtMonitor.old*.exe")) + list(here.glob("CourtMonitor.new*.exe")):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
