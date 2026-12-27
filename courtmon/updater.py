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


def __getattr__(name):
    """requests загружается только сетевыми функциями (latest, download): cleanup_old при запуске окна не тянет
    сетевой стек (контракт W4-A). updater.requests - для проверок, подменяющих requests.get."""
    if name == "requests":
        import requests
        return requests
    raise AttributeError(name)

REPO = "alexandervdanchenko-ai/Court"
# Файл программы в выпуске загружает только сборка GitHub Actions; файл, загруженный вручную (например, с
# украденным токеном), не устанавливается.
PUBLISHER = "github-actions[bot]"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
ASSET = "CourtMonitor.exe"                  # одиночный exe: старая схема и установки прежних версий
PACKAGE_ASSET = "CourtMonitor-win64.zip"   # пакет версии для новой раскладки
# Проверки новой версии до переключения указателя (функция (папка версии, манифест) -> причина отказа или None);
# заполняются ниже (W3-A3): совместимость схемы базы и резервная копия базы перед переходом (план 12.3).
PRE_SWITCH_CHECKS = []
# Перевод установок старой схемы (одиночный exe) на новую раскладку (W3-A3, план 7.1 «Выключенный компьютер»):
# пакет для перевода - из последнего выпуска (SHA256 от GitHub) либо, для проверок, из файла PACKAGE_ENV с суммой
# PACKAGE_SHA_ENV; перевод начинается через MIGRATE_DELAY с после запуска окна (не мешает запуску).
PACKAGE_ENV = "COURTMON_UPDATE_PACKAGE"
PACKAGE_SHA_ENV = "COURTMON_UPDATE_SHA256"
MIGRATE_DELAY = 30
HANDOVER_STATE = "handover.json"
HANDOVER_LIMIT = 3          # столько передач работы запускателю подряд без успешного запуска окна новой схемы
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class UpdateError(Exception):
    pass


def _commercial_mode():
    from .build_config import COMMERCIAL_BUILD
    return COMMERCIAL_BUILD


def _require_legacy_update_channel():
    """Пока подписанный коммерческий канал не настроен, не используем personal GitHub.
    У клиента нет vendor PAT, а старые метаданные GitHub не являются подписью владельца.
    """
    if _commercial_mode():
        raise UpdateError("Коммерческие обновления требуют подписанного сервиса обновлений. "
                          "До настройки этого сервиса скачивание и установка обновлений недоступны.")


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
    if _commercial_mode():
        from . import signed_updates
        try:
            info = signed_updates.latest(current_build())
            _refuse_rejected(info["version"], info["build"])
            return info
        except signed_updates.SignedUpdateError as ex:
            raise UpdateError(str(ex)) from None
    import time
    import requests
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
    _refuse_rejected(re.sub(r"^v|-build\d+$", "", tag), int(m.group(1)) if m else 0)
    return {"tag": tag, "build": int(m.group(1)) if m else 0, "package": package,
            "sha256": digest.split(":", 1)[1].lower() if digest.lower().startswith("sha256:") else "",
            "version": re.sub(r"^v|-build\d+$", "", tag), "notes": d.get("body") or "",
            "asset_url": asset["url"], "download_url": asset.get("browser_download_url"), "size": asset.get("size", 0)}


def _refuse_rejected(version, build):
    """Выпуск, с которого на этом компьютере выполнен откат (вручную или после сбоев при запуске), не ставится
    снова; следующий выпуск ставится как обычно."""
    from . import layout
    try:
        root = layout.version_root() if versioned() else layout.default_root()
        vid = layout.vid_for(version, build)
    except (layout.LayoutError, ValueError, TypeError):
        return
    if root is not None and vid in layout.read_rejected(root):
        raise UpdateError(f"Версия {version} (сборка {build}) на этом компьютере отменена (выполнен откат на "
                          "предыдущую); обновление будет установлено со следующей версией.")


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


def download(info, token="", progress=lambda done, total: None, package=None) -> Path:
    """Загружает новую версию в локальную папку обновлений (не в папку программы): в новой раскладке - пакет
    версии (zip), в старой схеме - CourtMonitor.exe; package=True - пакет и в старой схеме (перевод на новую
    раскладку). Контрольная сумма считается потоком при записи."""
    if _commercial_mode():
        from . import signed_updates
        try:
            # Only the isolated, versioned commercial installer can activate a signed package.
            if package is False or (package is None and not versioned()):
                raise UpdateError("Обновление из подписанного сервиса требует отдельной установки CourtMonitor-commercial.")
            return signed_updates.download(info, current_build(), True, progress)
        except signed_updates.SignedUpdateError as ex:
            raise UpdateError(str(ex)) from None
    if package is None:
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
    import requests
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
    if _commercial_mode():
        from . import commercial_install, layout
        try:
            commercial_install.verify_active_history(layout.version_root())
        except (ValueError, OSError, TypeError, layout.LayoutError):
            raise UpdateError("Запуск обновления не разрешён: активная версия не подтверждена.") from None
    spawn([str(launcher_path()), "--after-update", *extra_args])


def install_and_restart(new_file: Path, extra_args=(), launch=True, maintenance_token=None):
    """Подменяет файл программы и запускает новую версию (текущая после этого должна завершиться).
    launch=False — только подменить файл (запуск — launch_new, см. MainWindow.handover)."""
    if _commercial_mode():
        import sqlite3
        from . import __version__, backup, commercial_install, layout, maintenance
        from .paths import db_path
        from .product_scope import is_own_root
        if not is_frozen() or not versioned() or not is_own_root(layout.version_root()):
            raise UpdateError("Установка из подписанного сервиса требует отдельной коммерческой раскладки.")
        root = layout.version_root()
        current_vid = layout.vid_for(__version__, current_build())
        if layout.version_dir().name != current_vid:
            raise UpdateError("Исполняемый файл не совпадает с текущей коммерческой сборкой.")
        try:
            maintenance.require(db_path(), maintenance_token)
        except (maintenance.MaintenanceBusy, OSError, ValueError, sqlite3.Error):
            raise UpdateError("Сначала завершите операции и подготовьте безопасное переключение.") from None
        try:
            vid = commercial_install.activate(Path(new_file), root, current_vid, current_build(),
                                               [commercial_db_schema_check, backup_before_switch])
        except backup.BackupDestinationUnavailable as ex:
            raise UpdateError(f"Обновление не выполнено: {ex} Прежняя версия не заменена.") from None
        except (ValueError, OSError, layout.LayoutError):
            raise UpdateError("Коммерческое обновление не активировано. Проверьте подпись, "
                              "целостность пакета и резервную копию; прежняя версия не заменена.") from None
        if launch:
            launch_new(extra_args)
        return vid
    _require_legacy_update_channel()
    if not is_frozen():
        raise UpdateError("Установка обновления возможна только из собранной программы (CourtMonitor.exe).")
    if versioned():
        return _install_package(Path(new_file), extra_args, launch)
    import shutil
    import time
    why = backup_before_switch(None, {})          # резервная копия базы перед переходом (план 12.3)
    if why:
        _journal(f"Обновление не установлено: {why}")
        raise UpdateError(f"Обновление не установлено: {why}")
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


def commercial_current_matches():
    """Only the running active commercial executable can request a version switch."""
    from . import __version__, layout
    from .product_scope import is_own_root
    if not _commercial_mode() or not is_frozen() or not versioned():
        return False
    root = layout.version_root()
    if not is_own_root(root):
        return False
    vid = layout.vid_for(__version__, current_build())
    return layout.version_dir().name == vid and layout.read_pointer(root) == vid


def commercial_previous():
    from . import layout
    if not commercial_current_matches():
        raise UpdateError("Текущая коммерческая сборка не подтверждена.")
    root = layout.version_root()
    cur, prev = layout.read_pointer(root), layout.read_pointer(root, layout.PREVIOUS)
    if not prev or cur == prev or not layout.valid_vid(prev):
        raise UpdateError("Нет предыдущей сборки для отката.")
    return cur, prev


def rollback_commercial(expected, maintenance_token):
    """Manual GUI only; signed historical archive and current DB verified by core."""
    import sqlite3
    from . import backup, commercial_install, maintenance, layout
    from .paths import db_path
    try:
        maintenance.require(db_path(), maintenance_token)
        if commercial_previous() != tuple(expected):
            raise UpdateError("Выбранная предыдущая версия изменилась.")
        return commercial_install.rollback(layout.version_root(),
                                          [commercial_db_schema_check, backup_before_switch], expected)
    except backup.BackupDestinationUnavailable as ex:
        raise UpdateError(f"Откат не выполнен: {ex} Активная версия не изменена.") from None
    except (maintenance.MaintenanceBusy, ValueError, OSError, layout.LayoutError, sqlite3.Error):
        raise UpdateError("Откат не выполнен: требуется подтверждённая история и совместимая резервная копия.") from None


def _journal(text):
    try:
        from . import actionlog
        actionlog.record(text)
    except Exception:  # noqa - журнал не должен мешать
        pass


def _install_package(zip_path, extra_args=(), launch=True):
    """Новая раскладка: пакет -> versions\\<vid>, проверка манифеста и PRE_SWITCH_CHECKS, переключение указателя.
    При любой ошибке указатель не меняется и установка остаётся рабочей."""
    _require_legacy_update_channel()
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
    """При запуске окна: удалить файл предыдущей версии, оставшийся после обновления (старая схема) или лишние
    версии и брошенные распаковки (новая раскладка; занятые процессами версии не удаляются). В старой схеме -
    перевод установки на новую раскладку (W3-A3): передача работы запускателю, если раскладка уже есть, иначе
    перевод в фоне (migrate_or_handover)."""
    if _commercial_mode():
        # Never run personal migration, legacy cleanup/retarget or unverified pruning.
        return
    if versioned():
        from . import layout
        try:
            layout.prune()
        except OSError:
            pass
        _handover_done(layout.version_root())     # окно новой схемы запустилось - передача работы удалась
        for line in layout.pop_notices(layout.version_root()):     # сообщения сторожа запуска (откат, сбои)
            _journal(line)
        if os.name == "nt":
            import threading
            threading.Thread(target=retire_old_installs, args=(layout.version_root(),), daemon=True,
                             name="Прежняя установка").start()
        return
    if is_frozen():
        here = Path(sys.executable).parent
        for p in [here / "CourtMonitor.new.exe"] + list(here.glob("CourtMonitor.old*.exe")) + list(here.glob("CourtMonitor.new*.exe")):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
        if os.name == "nt":
            try:
                migrate_or_handover()
            except Exception as ex:  # noqa - перевод не должен мешать работе старой схемы (preload включён)
                _journal(f"Перевод на новую раскладку: {type(ex).__name__}: {ex}")


# ---------------------------------------------------------------- проверки перед переключением версии (W3-A3)
def _setting(key, default=""):
    """Настройка из базы без открытия Database (без миграций): чтение напрямую, секреты расшифровываются."""
    import sqlite3
    from .paths import db_path
    p = db_path()
    if not p.exists():
        return default
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return default
    if not row or row[0] is None:
        return default
    from . import secretstore
    try:
        return secretstore.unprotect(row[0]) if secretstore.is_secret(key) else row[0]
    except Exception:  # noqa
        return default


def db_schema_check(vdir, manifest):
    """Новая (или предыдущая - при откате) версия должна уметь открыть базу: её схема (manifest.db_schema; нет -
    схема 1) не ниже наименьшей совместимой версии кода, которую записала в базу самая новая из работавших версий.
    Иначе переключение запрещено: версия не запустится, а база останется как есть."""
    from . import db as dbmod
    from .paths import db_path
    try:
        state = dbmod.schema_of_file(db_path())
    except Exception as ex:  # noqa - базу не прочитать: не блокируется (версия сама проверит при открытии)
        _journal(f"Проверка схемы базы перед переключением версии: {ex}")
        return None
    if state is None:
        return None
    found, min_reader = state
    code = int(manifest.get("db_schema") or 1)
    if not dbmod.schema_compatible(found, min_reader, code):
        return (f"версия {manifest.get('vid')} понимает схему базы до {code}, а база уже изменена версией со схемой "
                f"{found} (нужна версия кода не ниже {min_reader}); восстановите базу из копии «перед обновлением» "
                "или установите более новую версию")
    need = int(manifest.get("db_min_reader") or 1)
    if need > dbmod.SCHEMA_VERSION:
        _journal(f"Версия {manifest.get('vid')} изменит схему базы несовместимо с этой версией: работающие процессы "
                 "прежней версии (серверы Claude Desktop) завершатся с записью в журнал и будут запущены заново.")
    return None


def commercial_db_schema_check(vdir, manifest):
    """Commercial switch fails closed on unreadable database or unknown compatibility."""
    import sqlite3
    from . import db as dbmod
    from .paths import db_path
    p = db_path()
    if not p.exists():
        return None
    try:
        con = sqlite3.connect(p.resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
        try:
            if con.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                return "Проверка базы не пройдена."
            found = con.execute("PRAGMA user_version").fetchone()[0]
            code = manifest["db_schema"]
            if found > code:
                row = con.execute("SELECT value FROM settings WHERE key=?", (dbmod.MIN_READER_KEY,)).fetchone()
                if not row or not 1 <= int(row[0]) <= code:
                    return "Совместимость схемы базы не подтверждена."
        finally:
            con.close()
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError):
        return "Не удалось безопасно проверить базу."
    return None


def backup_before_switch(vdir, manifest):
    """Резервная копия базы перед переходом на другую версию (план 12.3) - в папку резервных копий из настроек.
    Без копии переключение не выполняется. Восстановление - штатное (Настройки, резервные копии)."""
    from . import backup
    from .paths import db_path
    source = db_path()
    if not _commercial_mode() and not source.exists():
        return None

    class _Settings:
        @staticmethod
        def get_setting(key, default=""):
            return _setting(key, default)
    vid = (manifest or {}).get("vid")
    note = "перед_обновлением" + (f"_{vid}" if vid else "")
    try:
        if _commercial_mode():
            path = backup.make_backup(backup.backup_dir(source=source), source, note=note,
                                      require_existing=True)
        else:
            path = backup.make_backup(backup.backup_dir(_Settings()), note=note)
    except backup.BackupDestinationUnavailable:
        if _commercial_mode():
            raise
        return "Не удалось сохранить резервную копию базы."
    except Exception as ex:  # noqa - нет места, нет доступа к папке и т.п.
        return f"не удалось сделать резервную копию базы перед переходом на другую версию: {ex}"
    _journal(f"Резервная копия базы перед переходом на версию {vid or 'новую'}: {path}")
    return None


PRE_SWITCH_CHECKS[:] = [db_schema_check, backup_before_switch]
ROLLBACK_CHECKS = [db_schema_check, backup_before_switch]


# ---------------------------------------------------------------- перевод старой схемы на новую раскладку (W3-A3)
def layout_ready(root):
    """Новая раскладка на компьютере готова к работе: запускатель, верный указатель, exe активной версии.
    Возвращает (vid, сборка) или None."""
    from . import layout
    root = Path(root)
    vid = layout.read_pointer(root)
    if not vid or not (root / layout.LAUNCHER_NAME).is_file():
        return None
    vdir = root / layout.VERSIONS / vid
    if not (vdir / layout.exe_name(vid)).is_file():
        return None
    try:
        build = int(layout.load_manifest(vdir).get("build") or 0)
    except layout.LayoutError:
        return None
    return vid, build


def migrate_or_handover(root=None, delay=None, wait=False):
    """Старая схема (одиночный exe, в том числе в OneDrive или Local\\Programs): если новая раскладка уже есть и не
    старше этой версии - перевести внешние записи на запускатель и передать ему работу; иначе в фоне поставить пакет
    версии в %LOCALAPPDATA%\\CourtMonitor и перевести записи (работа продолжается в старой схеме с preload, со
    следующего запуска - новая). Прерывание на любом шаге оставляет рабочей старую или новую установку."""
    if _commercial_mode():
        # Не переходим из commercial onefile в возможную personal раскладку.
        # Нужен отдельный проверенный коммерческий установщик.
        return "commercial-migration-disabled"
    from . import layout
    root = Path(root) if root is not None else layout.default_root()
    ready = layout_ready(root)
    if ready and (ready[1] >= current_build() or _self_rejected(root)):
        # раскладка не старше этой версии; или эта версия на компьютере отменена откатом (рецензия W3-A3, раздел 4
        # п. 5) - работать из неё нельзя, передать работу раскладке
        retarget_external(root)
        if handover_allowed(root):
            return handover(root)
        return "handover-skipped"
    if delay is None:
        delay = float(os.environ.get("COURTMON_MIGRATE_DELAY") or MIGRATE_DELAY)
    import threading
    t = threading.Thread(target=_migrate_worker, args=(root, delay), daemon=True, name="Перевод на новую раскладку")
    t.start()
    if wait:
        t.join()
    return "migrating"


def _self_rejected(root):
    from . import __version__, layout
    try:
        return layout.vid_for(__version__, current_build()) in layout.read_rejected(root)
    except (layout.LayoutError, ValueError):
        return False


def _migrate_worker(root, delay):
    import time
    time.sleep(max(0.0, delay))
    try:
        vid = migrate(root)
        if vid:
            _journal(f"Программа переведена на новую раскладку ({root}, версия {vid}); со следующего запуска окно и "
                     "серверы Claude Desktop работают через запускатель.")
    except Exception as ex:  # noqa - повтор при следующем запуске
        _journal(f"Перевод на новую раскладку не выполнен (повтор при следующем запуске): {type(ex).__name__}: {ex}")


def _sha256_file(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()


def _migration_package(token):
    """Пакет версии для перевода: файл из PACKAGE_ENV (проверки; сумма PACKAGE_SHA_ENV обязательна) или пакет
    последнего выпуска (не старше этой версии; сумма от GitHub)."""
    _require_legacy_update_channel()
    env = os.environ.get(PACKAGE_ENV)
    if env:
        want = (os.environ.get(PACKAGE_SHA_ENV) or "").strip().lower()
        if not want or _sha256_file(env) != want:
            raise UpdateError("контрольная сумма пакета для перевода не совпадает")
        import shutil
        target = _target({"build": "migrate"}, ".zip")
        shutil.copyfile(env, target)
        return target
    info = latest(token)
    if not info.get("package"):
        raise UpdateError(f"в выпуске {info.get('tag')} нет пакета новой раскладки")
    if info["build"] < current_build():
        raise UpdateError(f"пакет выпуска {info.get('tag')} старше этой версии")
    return download(info, token, package=True)


def migrate(root):
    """Перевод: пакет -> %LOCALAPPDATA%\\CourtMonitor (layout.install_package: распаковка, манифест, проверки
    PRE_SWITCH_CHECKS, запускатель, указатель последним), затем внешние записи. Возвращает vid или None (уже
    переведено, перевод отложен или его выполняет другой процесс)."""
    _require_legacy_update_channel()
    import time
    from . import layout
    root = Path(root)
    ready = layout_ready(root)
    if ready and ready[1] >= current_build():
        retarget_external(root)
        return None
    if not os.environ.get(PACKAGE_ENV) and _setting("auto_update", "1") != "1":
        _journal("Перевод на новую раскладку отложен: автоматическое обновление выключено в настройках.")
        return None
    root.mkdir(parents=True, exist_ok=True)
    lock = root / "migrate.lock"
    try:
        if lock.exists() and time.time() - lock.stat().st_mtime > 3600:
            lock.unlink()
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except OSError:
        return None
    try:
        pkg = _migration_package(_setting("gh_token", ""))
        try:
            vid = layout.install_package(pkg, root, checks=PRE_SWITCH_CHECKS)
        except Exception as ex:  # noqa - как _install_package: установка цела, причина - в журнал
            import zipfile
            raise UpdateError("пакет повреждён" if isinstance(ex, zipfile.BadZipFile) else str(ex)) from None
        finally:
            try:
                Path(pkg).unlink()
            except OSError:
                pass
        retarget_external(root)
        remember_old_install(root)
        return vid
    finally:
        try:
            lock.unlink()
        except OSError:
            pass


def _is_old_exe(cmd, root):
    """Строка команды указывает на CourtMonitor*.exe вне корня новой раскладки (прежняя установка)."""
    low = (cmd or "").lower().replace("/", "\\")
    if "courtmonitor" not in low or ".exe" not in low or "courtmonitorsetup" in low:
        return False
    return (str(root).lower().replace("/", "\\").rstrip("\\") + "\\") not in low


def retarget_external(root):
    """Внешние записи прежней установки -> запускатель новой раскладки: автозапуск (если включён), записи Claude
    Desktop (если подключены; чужие коннекторы не трогаются), ярлыки пользователя (рабочий стол, меню Пуск, панель
    задач), указывающие на прежний exe. Повторный вызов ничего не меняет. Возвращает перечень изменений."""
    from . import layout
    root = Path(root)
    launcher = root / layout.LAUNCHER_NAME
    done = []
    try:
        import winreg
    except ImportError:                   # не Windows
        winreg = None
    if winreg is not None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_ALL_ACCESS) as k:
                try:
                    val = winreg.QueryValueEx(k, "CourtMonitor")[0]
                except OSError:
                    val = None
                if val and _is_old_exe(val, root):
                    winreg.SetValueEx(k, "CourtMonitor", 0, winreg.REG_SZ, f'"{launcher}" --minimized')
                    done.append("автозапуск")
        except OSError as ex:
            _journal(f"Автозапуск не переведён на запускатель: {ex}")
    try:
        if retarget_claude(root):
            done.append("Claude Desktop")
    except Exception as ex:  # noqa - чужой или повреждённый файл настроек Claude Desktop
        _journal(f"Записи Claude Desktop не переведены на запускатель: {ex}")
    n = retarget_shortcuts(root)
    if n:
        done.append(f"ярлыки ({n})")
    if done:
        _journal("Переведено на запускатель новой раскладки: " + ", ".join(done))
    return done


def retarget_claude(root):
    """Записи коннекторов программы в Claude Desktop, указывающие на прежний exe, - на запускатель. Меняется только
    command; args, env и прочие поля записи сохраняются, отсутствующие коннекторы не добавляются, чужие не
    трогаются (рецензия W3-A3, Р4). Возвращает список изменённых файлов."""
    import json
    from . import claude_desktop as CD, layout
    launcher = str(Path(root) / layout.LAUNCHER_NAME)
    changed = []
    for path in CD.config_paths():
        try:
            data = CD._load(path)
        except Exception:  # noqa - повреждённый файл не трогается
            continue
        servers = data.get("mcpServers") or {}
        hit = False
        for k in CD.KEYS:
            e = servers.get(k)
            if isinstance(e, dict) and _is_old_exe(e.get("command"), root):
                e["command"] = launcher
                hit = True
        if hit:
            path.with_suffix(".json.bak").write_bytes(path.read_bytes())
            tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, path)
            changed.append(path)
    return changed


# Shell.Application (ShellLinkObject) работает с путями в Юникоде; WScript.Shell не сохраняет ярлык с не-ASCII путём
# (профиль «Данченко»: «Value does not fall within the expected range», проверено заданием Update)
_SHORTCUTS_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$launcher = $env:CM_LAUNCHER; $root = $env:CM_ROOT.TrimEnd('\') + '\'; $n = 0
$sh = New-Object -ComObject Shell.Application
$dirs = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'),
          (Join-Path $env:APPDATA 'Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar'))
foreach ($d in $dirs) {
  if (-not $d -or -not (Test-Path -LiteralPath $d)) { continue }
  foreach ($f in Get-ChildItem -LiteralPath $d -Filter *.lnk -Recurse -ErrorAction SilentlyContinue) {
    $item = $sh.Namespace($f.DirectoryName).ParseName($f.Name)
    if (-not $item) { continue }
    $link = $item.GetLink
    if (-not $link) { continue }
    $t = [string]$link.Path
    $name = [IO.Path]::GetFileName($t)
    if ($t -and ($name -like 'CourtMonitor*.exe') -and -not ($name -like 'CourtMonitorSetup*') -and
        -not $t.ToLower().StartsWith($root.ToLower())) {
      $link.Path = $launcher; $link.WorkingDirectory = $root.TrimEnd('\'); $link.Save(); $n++
    }
  }
}
Write-Output $n
"""


def retarget_shortcuts(root):
    """Ярлыки пользователя на прежний exe -> запускатель (Windows, через Shell.Application). Возвращает число ярлыков."""
    if sys.platform != "win32":
        return 0
    import subprocess
    from . import layout
    env = dict(os.environ, CM_LAUNCHER=str(Path(root) / layout.LAUNCHER_NAME), CM_ROOT=str(root))
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                            _SHORTCUTS_PS], capture_output=True, timeout=60, env=env,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        n = int((r.stdout or b"0").decode("ascii", "replace").strip().splitlines()[-1] or 0)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as ex:
        _journal(f"Ярлыки прежней установки не переведены: {ex}")
        return 0
    if r.returncode or r.stderr.strip():
        _journal("Ярлыки прежней установки: " + r.stderr.decode("utf-8", "replace")[-500:])
    return n


def _handover_state(root):
    import json
    try:
        return json.loads((Path(root) / HANDOVER_STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def handover_allowed(root) -> bool:
    """Передача работы запускателю не зацикливается: после HANDOVER_LIMIT передач подряд, после которых окно новой
    схемы так и не запустилось, старая копия сутки работает сама (старая схема, preload включён)."""
    import time
    st = _handover_state(root)
    if int(st.get("attempts") or 0) >= HANDOVER_LIMIT and time.time() - float(st.get("at") or 0) < 86400:
        _journal(f"Окно новой раскладки не запустилось после {HANDOVER_LIMIT} передач работы - программа работает "
                 "из прежнего файла (старая схема).")
        return False
    return True


def _handover_done(root):
    if root is None:
        return
    try:
        (Path(root) / HANDOVER_STATE).unlink()
    except OSError:
        pass


def handover(root, terminate=True):
    """Запустить окно через запускатель новой раскладки и завершить эту копию (старая схема, до открытия базы).
    Новая копия (--restart) дожидается, пока эта освободит канал программы."""
    _require_legacy_update_channel()
    import json
    import time
    from . import layout
    from .selfproc import spawn
    st = _handover_state(root)
    st = {"attempts": int(st.get("attempts") or 0) + 1, "at": time.time(), "from": sys.executable}
    try:
        (Path(root) / HANDOVER_STATE).write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    remember_old_install(root)
    args = [a for a in sys.argv[1:] if a not in ("--after-update", "--restart")]
    spawn([str(Path(root) / layout.LAUNCHER_NAME), "--restart", *args])
    _journal(f"Программа запущена через запускатель новой раскладки ({root}); прежний файл {sys.executable} "
             "больше не используется.")
    if not terminate:
        return "handover"
    try:
        from . import actionlog
        actionlog.shutdown()
    except Exception:  # noqa
        pass
    _terminate_self()


def _terminate_self(code=0):
    """Завершение без DLL_PROCESS_DETACH (как main.handover_exit): база ещё не открыта, Qt загружен."""
    for s in (sys.stdout, sys.stderr):
        try:
            s.flush()
        except Exception:  # noqa
            pass
    if os.name == "nt":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            k.GetCurrentProcess.restype = ctypes.c_void_p
            k.TerminateProcess(ctypes.c_void_p(k.GetCurrentProcess()), code)
        except Exception:  # noqa
            pass
    os._exit(code)



# ---------------------------------------------------------------- прежняя установка (рецензия W3-A2, условие (б))
RETIRED = "retired.json"
OLD_INSTALLS = "old-installs.json"      # прежние одиночные exe, с которых выполнен перевод или передача работы


def remember_old_install(root, exe=None):
    import json
    p = Path(root) / OLD_INSTALLS
    try:
        have = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        have = []
    exe = str(exe or sys.executable)
    if exe not in have:
        have.append(exe)
        try:
            p.write_text(json.dumps(have, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
RETIRED_SUFFIX = ".отключён"
RETIRED_NOTE = "Программа перенесена.txt"


def _old_candidates(root):
    """Где мог остаться прежний одиночный CourtMonitor.exe: файл, передавший работу запускателю (handover.json),
    папка прежнего установщика (%LOCALAPPDATA%\\Programs\\CourtMonitor), папки из записей удаления прежнего
    установщика (HKCU и HKLM)."""
    import json
    out = []
    try:
        out += [Path(x) for x in json.loads((Path(root) / OLD_INSTALLS).read_text(encoding="utf-8"))]
    except (OSError, ValueError, TypeError):
        pass
    local = os.environ.get("LOCALAPPDATA")
    if local:
        out.append(Path(local) / "Programs" / "CourtMonitor" / "CourtMonitor.exe")
    try:
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
            try:
                with winreg.OpenKey(hive, base) as k:
                    i = 0
                    while True:
                        try:
                            name = winreg.EnumKey(k, i)
                        except OSError:
                            break
                        i += 1
                        if "COURTMON" not in name.upper():
                            continue
                        try:
                            with winreg.OpenKey(k, name) as sub:
                                loc = winreg.QueryValueEx(sub, "InstallLocation")[0]
                            out.append(Path(loc) / "CourtMonitor.exe")
                        except OSError:
                            pass
            except OSError:
                pass
    except ImportError:
        pass
    seen, res = set(), []
    for p in out:
        key = os.path.normcase(str(p))
        if key not in seen:
            seen.add(key)
            res.append(p)
    return res


# Папки облачных хранилищ: файл в них общий для нескольких компьютеров - его переименование ушло бы на остальные
# (рецензия W3-A3, С3). Сверяются части пути (без учёта регистра).
SYNC_DIR_NAMES = ("onedrive", "yandexdisk", "yandex.disk", "яндекс.диск", "яндексдиск", "google drive", "googledrive",
                  "мой диск", "my drive", "dropbox", "icloud", "icloud drive", "icloudrive", "box", "box sync",
                  "mega", "megasync", "nextcloud", "owncloud", "pcloud", "pcloud drive", "sync", "tresorit",
                  "seafile", "synology drive", "mail.ru cloud", "облако mail.ru")
SYNC_ENV = ("OneDrive", "OneDriveCommercial", "OneDriveConsumer", "YANDEX_DISK", "DROPBOX")
# атрибуты файлов облачных поставщиков (файл заменителя, закреплён/откреплён, выгружен)
_CLOUD_ATTRS = 0x00001000 | 0x00040000 | 0x00080000 | 0x00100000 | 0x00400000


def unsafe_to_retire(exe):
    """Причина не трогать прежний exe или None (безопасно: локальный диск, вне облачных папок). Белый список:
    при любом сомнении (сетевой путь, облачная папка, атрибуты облачного файла, не удаётся проверить) - не трогать."""
    try:
        p = Path(os.path.abspath(str(exe)))
    except (TypeError, ValueError):
        return "путь не распознан"
    text = str(p)
    if text.startswith(("\\\\", "//")):
        return "сетевая папка"
    low_parts = [x.lower() for x in p.parts]
    for name in SYNC_DIR_NAMES:
        if any(part == name or part.startswith(name + " ") or part.startswith(name + "-") for part in low_parts):
            return f"папка облачного хранилища ({name})"
    for var in SYNC_ENV:
        root = os.environ.get(var)
        if root and os.path.normcase(text).startswith(os.path.normcase(os.path.abspath(root)) + os.sep):
            return f"папка облачного хранилища ({var})"
    if sys.platform == "win32":
        try:
            import ctypes
            k = ctypes.windll.kernel32
            attrs = k.GetFileAttributesW(text)
            if attrs == 0xFFFFFFFF:
                return "не удаётся прочитать атрибуты файла"
            if attrs & _CLOUD_ATTRS:
                return "файл облачного хранилища"
            drive = p.drive + "\\"
            if k.GetDriveTypeW(drive) != 3:          # DRIVE_FIXED
                return "не локальный жёсткий диск"
        except Exception:  # noqa - проверить не удалось: не трогать
            return "проверка расположения не удалась"
    return None


def retire_old_installs(root):
    """Окно новой раскладки (один раз на версию): ярлыки и закреплённые значки прежней установки - на запускатель
    (retarget_external), затем прежний одиночный CourtMonitor.exe вне корня переименовывается в
    «CourtMonitor.exe.отключён» (файл не запускается двойным щелчком, его код 0.68.x больше не перепишет записи
    Claude Desktop на себя); рядом - пояснение. Только в безопасных местах (unsafe_to_retire: локальный диск, вне
    облачных папок - иначе переименование ушло бы на другие компьютеры); в папке без права записи (Program Files) -
    запись в журнал.
    Возвращает список отключённых файлов."""
    import json
    from . import layout
    if root is None:
        return []
    root = Path(root)
    marker = root / RETIRED
    vid = layout.read_pointer(root)
    try:
        if json.loads(marker.read_text(encoding="utf-8")).get("vid") == vid:
            return []
    except (OSError, ValueError):
        pass
    try:
        retarget_external(root)
    except Exception as ex:  # noqa
        _journal(f"Перевод записей прежней установки: {ex}")
    done = []
    for exe in _old_candidates(root):
        try:
            if not exe.is_file() or (str(root).lower() + os.sep) in str(exe).lower():
                continue
        except OSError:
            continue
        why = unsafe_to_retire(exe)
        if why:
            _journal(f"Прежний файл программы не отключается ({why}): {exe}. Он больше не используется: ярлыки, "
                     "автозапуск и Claude Desktop переведены на новый запуск.")
            continue
        target = exe.with_name(exe.name + RETIRED_SUFFIX)
        try:
            if target.exists():
                target.unlink()
            exe.rename(target)
            (exe.parent / RETIRED_NOTE).write_text(
                "Программа «Мониторинг судебных дел» перенесена в папку %LOCALAPPDATA%\\CourtMonitor и запускается "
                "ярлыком из меню «Пуск». Прежний файл переименован в «CourtMonitor.exe.отключён»; чтобы вернуть его, "
                "уберите из имени «.отключён».\r\n", encoding="utf-8")
            done.append(str(exe))
            _journal(f"Прежний файл программы отключён (переименован): {exe} -> {target.name}")
        except OSError as ex:
            _journal(f"Прежний файл программы не отключён ({exe}): {ex}")
    try:
        marker.write_text(json.dumps({"vid": vid, "retired": done}, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return done
