r"""Проверка и установка обновлений из выпусков (Releases) репозитория на GitHub.

Две схемы установки (план оптимизации, раздел 7.1; контракт docs/perf/wave-3-contracts.md):

- новая раскладка (папка на версию, courtmon/layout.py): скачивается пакет CourtMonitor-win64.zip, распаковывается
  в %LOCALAPPDATA%\CourtMonitor\versions\<vid>, проверяется по манифесту (SHA256 каждого файла), указатель
  активной версии переключается атомарно; программа перезапускается через постоянный запускатель. Работающие
  копии (серверы Claude Desktop) продолжают работать из своей папки версии, которую никто не меняет;
- старая схема (одиночный CourtMonitor.exe): работающий файл .exe в Windows нельзя перезаписать, но можно
  переименовать: текущий файл переименовывается в CourtMonitor.old.exe, новый сохраняется под прежним именем,
  программа перезапускается, старый файл удаляется при следующем запуске.

Выпуск содержит оба файла: CourtMonitor.exe нужен установкам прежних версий (их updater ищет файл ровно с этим
именем). Данные (база, папки дел) при обновлении не затрагиваются."""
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
ASSET = "CourtMonitor.exe"                  # одиночный exe: старая схема и установки прежних версий
PACKAGE_ASSET = "CourtMonitor-win64.zip"   # пакет версии для новой раскладки
# Точка расширения W3-A3: проверки новой версии до переключения указателя (схема базы, совместимость);
# функция (папка версии, манифест) -> строка причины отказа или None.
PRE_SWITCH_CHECKS = []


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


def versioned() -> bool:
    """Программа работает в новой раскладке (exe в папке versions\\<vid>)."""
    from . import layout
    return layout.versioned()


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
    package = None
    pkg = next((a for a in d.get("assets", []) if a.get("name") == PACKAGE_ASSET), None)
    if pkg and (pkg.get("uploader") or {}).get("login") == PUBLISHER and \
            (pkg.get("digest") or "").lower().startswith("sha256:"):
        package = {"asset_url": pkg["url"], "download_url": pkg.get("browser_download_url"),
                   "size": pkg.get("size", 0), "sha256": pkg["digest"].split(":", 1)[1].lower()}
    return {"tag": tag, "build": int(m.group(1)) if m else 0, "package": package,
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


def _target(info, ext=".exe"):
    """Свободное имя файла для загрузки (прежний файл может быть ещё занят)."""
    import time
    d = updates_dir()
    for p in list(d.glob("CourtMonitor-*.exe")) + list(d.glob("CourtMonitor-*.zip")):   # остатки прошлых загрузок
        try:
            p.unlink()
        except OSError:
            pass
    return d / f"CourtMonitor-{info.get('build', 'new')}-{int(time.time())}{ext}"


def check_writable():
    """Папка программы должна быть доступна для записи: в «Program Files» без прав администратора файл программы
    заменить нельзя. Проверяется до загрузки, чтобы не скачивать обновление впустую."""
    if not is_frozen():
        return
    if versioned():
        from . import layout
        here = layout.version_root() / layout.VERSIONS
    else:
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


def _head(path, n=2) -> bytes:
    """Первые байты файла (сигнатура) - без чтения всего файла в память."""
    with open(path, "rb") as f:
        return f.read(n)


def download(info, token="", progress=lambda done, total: None) -> Path:
    """Загружает новую версию в локальную папку обновлений (не в папку программы): в новой раскладке - пакет
    версии (zip), в старой схеме - CourtMonitor.exe. Контрольная сумма считается потоком при записи."""
    check_writable()
    package = versioned()
    if package:
        src = info.get("package")
        if not src:
            raise UpdateError("В последнем выпуске нет пакета обновления для этой установки (CourtMonitor-win64.zip).")
        info = dict(info, asset_url=src["asset_url"], download_url=src.get("download_url"), size=src.get("size", 0),
                    sha256=src.get("sha256", ""))
    target = _target(info, ".zip" if package else ".exe")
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
    if target.stat().st_size < 1_000_000 or _head(target) != (b"PK" if package else b"MZ"):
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
    """Запустить установленную (новую) версию программы: по постоянному пути (запускатель новой раскладки
    выберет активную версию; в старой схеме на месте файла уже новая версия)."""
    from .paths import launcher_path
    from .selfproc import spawn
    spawn([str(launcher_path()), "--after-update", *extra_args])


def install_and_restart(new_file: Path, extra_args=(), launch=True):
    """Подменяет файл программы и запускает новую версию (текущая после этого должна завершиться).
    launch=False — только подменить файл (запуск — launch_new, см. MainWindow.handover)."""
    if not is_frozen():
        raise UpdateError("Установка обновления возможна только из собранной программы (CourtMonitor.exe).")
    if versioned():
        return _install_package(Path(new_file), extra_args, launch)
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


def _journal(text):
    try:
        from . import actionlog
        actionlog.record(text)
    except Exception:  # noqa - журнал не должен мешать
        pass


def _install_package(zip_path, extra_args=(), launch=True):
    """Новая раскладка: пакет -> versions\\<vid>, проверка манифеста и PRE_SWITCH_CHECKS, переключение указателя.
    При любой ошибке указатель не меняется и установка остаётся рабочей."""
    from . import layout
    try:
        vid = layout.install_package(zip_path, layout.version_root(), checks=PRE_SWITCH_CHECKS)
    except Exception as ex:  # noqa - zipfile.BadZipFile («Bad CRC-32»), LayoutError, OSError и др.: установка цела
        import zipfile
        what = "пакет обновления повреждён (повторите загрузку)" if isinstance(ex, zipfile.BadZipFile) else str(ex)
        _journal(f"Обновление не установлено: {type(ex).__name__}: {ex}")
        raise UpdateError(f"Обновление не установлено: {what}")
    finally:
        try:
            Path(zip_path).unlink()
        except OSError:
            pass
    if launch:
        launch_new(extra_args)
    return vid


def cleanup_old():
    """При запуске: удалить файл предыдущей версии, оставшийся после обновления (старая схема) или лишние
    версии и брошенные распаковки (новая раскладка; занятые процессами версии не удаляются)."""
    if versioned():
        # W3-A3: здесь же (ветка старой схемы ниже) - перевод старых установок на новую раскладку
        from . import layout
        try:
            layout.prune()
        except OSError:
            pass
        return
    if is_frozen():
        here = Path(sys.executable).parent
        for p in [here / "CourtMonitor.new.exe"] + list(here.glob("CourtMonitor.old*.exe")) + list(here.glob("CourtMonitor.new*.exe")):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
