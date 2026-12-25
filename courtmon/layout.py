"""Раскладка установки «папка на версию» и постоянный запускатель (план оптимизации, раздел 7.1, вариант Б).

    %LOCALAPPDATA%\\CourtMonitor\\
        CourtMonitor.exe              постоянный запускатель (launcher/launcher.c)
        current, previous             указатели активной и предыдущей версии
        versions\\<vid>\\              сборка PyInstaller --onedir: CourtMonitor-<vid>.exe, _internal\\,
                                      launcher\\CourtMonitor.exe, manifest.json, .inuse

Указатель - одна строка UTF-8: путь к exe версии относительно корня (versions\\<vid>\\CourtMonitor-<vid>.exe).
Переключается атомарно и только на версию, прошедшую проверку манифеста (verify). Процесс версии держит открытым
файл .inuse своей папки (hold_version), пока работает: такую версию очистка (prune) не удаляет.
Контракт: docs/perf/wave-3-contracts.md. Модуль лёгкий (только стандартная библиотека): импортируется первой
строкой main.py во всех режимах.
"""
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path, PurePath, PureWindowsPath

from . import personal_test_scope as _test_scope
from .personal_update_hold import HOLD_MESSAGE, activation_allowed

LAUNCHER_NAME = _test_scope.TEST_LAUNCHER if _test_scope.enabled() else "CourtMonitor.exe"
POINTER = "current"
PREVIOUS = "previous"
VERSIONS = "versions"
MANIFEST = "manifest.json"
INUSE = ".inuse"
NO_PRELOAD_FLAG = "no-preload"
LAUNCHER_ENV = "COURTMON_LAUNCHER"
KEEP_VERSIONS = 3
LAUNCHER_IN_VERSION = "launcher/" + LAUNCHER_NAME
_VID_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,63}$")
_held = []                      # открытый замок .inuse текущего процесса (держится до завершения)


class LayoutError(Exception):
    pass


# ---------------------------------------------------------------- пути
def default_root() -> Path:
    """Корень установки: %LOCALAPPDATA%\\CourtMonitor (вне OneDrive; требование 11)."""
    if _test_scope.enabled():
        return _test_scope.test_install_root()
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "CourtMonitor"


def _exe(exe=None):
    return Path(exe if exe is not None else sys.executable)


def version_root(exe=None):
    """Корень установки, если exe лежит в <корень>\\versions\\<vid>\\; иначе None. Только по пути, без диска."""
    p = _exe(exe)
    try:
        vdir = p.parent
        if vdir.parent.name.lower() == VERSIONS and valid_vid(vdir.name):
            root = vdir.parent.parent
            if _test_scope.enabled() and (
                    not _same(root, _test_scope.test_install_root())
                    or p.name.lower() != exe_name(vdir.name).lower()):
                return None
            return root
    except (ValueError, OSError):
        pass
    return None


def version_dir(exe=None):
    root = version_root(exe)
    return _exe(exe).parent if root is not None else None


def versioned(exe=None) -> bool:
    """Собранная программа запущена из папки версии новой раскладки."""
    return bool(getattr(sys, "frozen", False)) and version_root(exe) is not None


def launcher_path() -> Path:
    """Постоянный путь программы для внешней конфигурации (Claude Desktop, автозапуск, перезапуск): в новой
    раскладке - запускатель в корне установки, а не exe версии; в старой схеме и из исходников - sys.executable."""
    if _test_scope.enabled():
        return _test_scope.test_install_root() / _test_scope.TEST_LAUNCHER
    if versioned():
        return version_root() / LAUNCHER_NAME
    return Path(sys.executable)


def external_path() -> Path:
    """Путь программы для ВНЕШНИХ записей (Claude Desktop, автозапуск). Как launcher_path, но и одиночный exe старой
    схемы, если на компьютере уже есть новая раскладка (запускатель и указатель в %LOCALAPPDATA%\\CourtMonitor),
    пишет запускатель: две установки рядом не переписывают записи друг у друга (рецензия W3-A2, С1). Перезапуск и
    обновление старой копии по-прежнему идут через её собственный файл (launcher_path)."""
    _test_scope.deny_unverified_external_operation()
    if versioned():
        return launcher_path()
    if getattr(sys, "frozen", False):
        root = default_root()
        if (root / LAUNCHER_NAME).is_file() and read_pointer(root):
            return root / LAUNCHER_NAME
    return Path(sys.executable)


def _same(a, b) -> bool:
    try:
        return os.path.normcase(os.path.abspath(str(a))) == os.path.normcase(os.path.abspath(str(b)))
    except (TypeError, ValueError):
        return False


def launched_by_launcher() -> bool:
    """Процесс запущен постоянным запускателем из versions\\<vid> (признак COURTMON_LAUNCHER ставит запускатель)."""
    env = os.environ.get(LAUNCHER_ENV)
    if not env or not versioned():
        return False
    return _same(Path(env).parent, version_root())


def no_preload_requested() -> bool:
    """Экспериментальная настройка K2: отключить принудительную загрузку кода. Действует только вместе с
    launched_by_launcher() (см. preload.required)."""
    if os.environ.get("COURTMON_NO_PRELOAD") == "1":
        return True
    root = version_root() if versioned() else None
    return bool(root and (root / NO_PRELOAD_FLAG).exists())


# ---------------------------------------------------------------- имена версии
def valid_vid(vid) -> bool:
    return bool(vid) and bool(_VID_RE.match(str(vid))) and ".." not in str(vid)


def vid_for(version: str, build) -> str:
    vid = f"{version}-b{int(build)}"
    if not valid_vid(vid):
        raise LayoutError(f"недопустимый идентификатор версии: {vid!r}")
    return vid


def exe_name(vid: str) -> str:
    if _test_scope.enabled():
        return f"CourtMonitorPersonalTest-{vid}.exe"
    return f"CourtMonitor-{vid}.exe"


def pointer_text(vid: str) -> str:
    return f"{VERSIONS}\\{vid}\\{exe_name(vid)}"


# ---------------------------------------------------------------- указатель
def parse_pointer(text):
    """Текст указателя -> vid или None (те же правила, что у запускателя: относительный путь без диска и '..')."""
    if text is None:
        return None
    t = text.lstrip("﻿").strip()
    if not t or ".." in t:
        return None
    w = PureWindowsPath(t)
    if w.drive or w.root or t.startswith(("/", "\\")):
        return None
    parts = w.parts
    if len(parts) != 3 or parts[0].lower() != VERSIONS or not valid_vid(parts[1]):
        return None
    if parts[2].lower() != exe_name(parts[1]).lower():
        return None
    return parts[1]


def read_pointer(root, name=POINTER):
    if _test_scope.enabled():
        if name not in (POINTER, PREVIOUS) or not _same(root, _test_scope.test_install_root()):
            return None  # never inspect a stable installation pointer in TEST
        try:
            _test_scope._reject_reparse(Path(root) / name)
        except _test_scope.PersonalTestScopeError:
            return None
    try:
        raw = (Path(root) / name).read_bytes()[:4096]
        return parse_pointer(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError):
        return None


def _retry(fn, attempts=6, pause=0.5):
    for i in range(attempts):
        try:
            return fn()
        except OSError:
            if i == attempts - 1:
                raise
            time.sleep(pause)


def write_pointer(root, vid, name=POINTER):
    """Атомарная запись указателя: временный файл (fsync) и os.replace (MoveFileEx с заменой)."""
    _test_scope.deny_unverified_external_operation()
    if not valid_vid(vid):
        raise LayoutError(f"недопустимый идентификатор версии: {vid!r}")
    root = Path(root)
    tmp = root / f"{name}.tmp-{os.getpid()}"
    with open(tmp, "wb") as f:
        f.write((pointer_text(vid) + "\r\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    try:
        _retry(lambda: os.replace(tmp, root / name))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def switch(root, vid):
    """Сделать версию активной: previous := current, current := vid. Возвращает прежний vid (или None).
    Проверка целостности - до вызова (install_package)."""
    _test_scope.deny_unverified_external_operation()
    root = Path(root)
    vdir = root / VERSIONS / vid
    if not (vdir / exe_name(vid)).is_file():
        raise LayoutError(f"нет исполняемого файла версии {vid}")
    old = read_pointer(root)
    if old and old != vid:
        write_pointer(root, old, PREVIOUS)
    write_pointer(root, vid, POINTER)
    return old


# ---------------------------------------------------------------- манифест
def _sha256(path, chunk=1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _files(vdir):
    vdir = Path(vdir)
    for p in sorted(vdir.rglob("*")):
        if p.is_file():
            rel = p.relative_to(vdir).as_posix()
            if rel in (MANIFEST, INUSE) or rel.startswith(INUSE):
                continue
            yield rel, p


def manifest_identity():
    """Product marker for the package contract; TEST packaging remains blocked."""
    if _test_scope.enabled():
        return {"app": _test_scope.TEST_MANIFEST_PRODUCT, "edition": _test_scope.TEST_MANIFEST_EDITION}
    return {"app": "CourtMonitor"}


def make_manifest(vdir, version, build, exe, db_schema=None, db_min_reader=None) -> dict:
    """Манифест папки версии (пишется в manifest.json сборкой; см. tools/packaging/make_package.py)."""
    _test_scope.deny_unverified_external_operation()
    vdir = Path(vdir)
    vid = vdir.name
    files = {rel: [p.stat().st_size, _sha256(p)] for rel, p in _files(vdir)}
    if exe not in files:
        raise LayoutError(f"в папке версии нет {exe}")
    m = {"schema": 1, **manifest_identity(), "version": version, "build": int(build), "vid": vid, "exe": exe,
         "launcher": LAUNCHER_IN_VERSION if LAUNCHER_IN_VERSION in files else None, "db_schema": db_schema,
         "files": files}
    if db_min_reader is not None:
        m["db_min_reader"] = int(db_min_reader)      # W3-A3: наименьшая версия кода, совместимая со схемой версии
    (vdir / MANIFEST).write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return m


def load_manifest(vdir):
    try:
        manifest = Path(vdir) / MANIFEST
        if _test_scope.enabled():
            _test_scope._reject_reparse(manifest)
        m = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError, _test_scope.PersonalTestScopeError) as ex:
        raise LayoutError(f"манифест версии не читается: {ex}") from None
    if not isinstance(m, dict) or m.get("schema") != 1 or not isinstance(m.get("files"), dict):
        raise LayoutError("неизвестный формат манифеста версии")
    if _test_scope.enabled():
        identity = manifest_identity()
        launcher = "launcher/" + _test_scope.TEST_LAUNCHER
        if (m.get("app") != identity["app"] or m.get("edition") != identity["edition"]
                or m.get("launcher") != launcher or launcher not in m["files"]):
            raise LayoutError("манифест другой редакции или без тестового запускателя")
    elif (m.get("app") == _test_scope.TEST_MANIFEST_PRODUCT
          or m.get("edition") == _test_scope.TEST_MANIFEST_EDITION):
        # Keep legacy stable manifests compatible, but never accept the explicit test product.
        raise LayoutError("манифест персональной тестовой редакции не подходит рабочей версии")
    return m


def _safe_rel(rel) -> bool:
    if not isinstance(rel, str) or not rel or "\\" in rel or ".." in PurePath(rel).parts:
        return False
    return not (rel.startswith("/") or PureWindowsPath(rel).drive)


def verify(vdir, hashes=True, vid=None):
    """Проверка целостности папки версии по манифесту: пустой список - цела; иначе перечень расхождений.
    Файлы читаются потоком (1 МБ), без загрузки целиком в память. vid - если папка ещё временная (распаковка)."""
    vdir = Path(vdir)
    vid = vid or vdir.name
    try:
        m = load_manifest(vdir)
    except LayoutError as ex:
        return [str(ex)]
    bad = []
    if m.get("vid") != vid:
        bad.append(f"манифест другой версии: {m.get('vid')!r}")
    if m.get("exe") != exe_name(vid) or m.get("exe") not in m["files"]:
        bad.append(f"исполняемый файл версии не описан: {m.get('exe')!r}")
    for rel, meta in m["files"].items():
        if not _safe_rel(rel) or (_test_scope.enabled() and ":" in rel):
            bad.append(f"недопустимый путь в манифесте: {rel!r}")
            continue
        p = vdir / rel
        if _test_scope.enabled():
            try:
                _test_scope._reject_reparse(p)
            except _test_scope.PersonalTestScopeError:
                bad.append("недопустимая ссылка в тестовом пакете")
                continue
        try:
            size, digest = int(meta[0]), str(meta[1]).lower()
        except (TypeError, ValueError, IndexError):
            bad.append(f"{rel}: неверная запись манифеста")
            continue
        if not p.is_file():
            bad.append(f"{rel}: нет файла")
        elif p.stat().st_size != size:
            bad.append(f"{rel}: размер {p.stat().st_size}, ожидался {size}")
        elif hashes and _sha256(p) != digest:
            bad.append(f"{rel}: контрольная сумма не совпадает")
        if len(bad) > 20:
            bad.append("...")
            break
    return bad


# ---------------------------------------------------------------- использование версии
def hold_version():
    """Замок использования: открыть versions\\<vid>\\.inuse на всё время работы процесса (требование 5).
    Вне новой раскладки ничего не делает. Ошибки не мешают запуску. Затем - сторож запуска (откат после
    повторяющихся сбоев при запуске, W3-A3; startup_guard)."""
    _test_scope.deny_unverified_external_operation()
    if _held or not versioned():
        return None
    p = version_dir() / INUSE
    try:
        _held.append(open(p, "ab"))        # noqa: SIM115 - держится открытым до завершения процесса
    except OSError:
        p = None
        if activation_allowed() is not True:
            _hold_refusal(version_root(), "Не подтверждено владение файлами текущей версии.")
    try:
        startup_guard()
    except Exception:
        if activation_allowed() is not True:
            _hold_refusal(version_root(), "Не удалось проверить текущую версию.")
    return p


def in_use(vdir) -> bool:
    """Версией пользуется хотя бы один процесс. В Windows открытый процессом .inuse (без FILE_SHARE_DELETE) не
    переименовывается: проба - переименование туда и обратно."""
    p = Path(vdir) / INUSE
    if not p.exists():
        return False
    probe = p.with_name(INUSE + ".probe")
    try:
        os.replace(p, probe)
    except OSError:
        return True
    try:
        os.replace(probe, p)
    except OSError:
        # гонка с hold_version: процесс уже создал новый .inuse и держит его - проба не нужна
        try:
            probe.unlink()
        except OSError:
            pass
        return in_use(vdir) if p.exists() else False
    return False


def _build_of(vdir):
    try:
        return int(load_manifest(vdir).get("build") or 0)
    except (LayoutError, TypeError, ValueError):
        return 0


def _discard(path) -> bool:
    """Снять папку с учёта переименованием (не удаётся, если в ней открыт файл) и удалить."""
    path = Path(path)
    trash = path.parent / f".trash-{path.name.lstrip('.')}-{int(time.time() * 1000)}"
    try:
        os.replace(path, trash)
    except OSError:
        return False
    shutil.rmtree(trash, ignore_errors=True)
    return True


def prune(root=None, keep=KEEP_VERSIONS, stale_after=3600):
    """Удалить лишние версии: остаются текущая, предыдущая и самые новые до keep; занятые не трогаются.
    Заодно - брошенные распаковки (.partial-*, старше stale_after с), .trash-* и прежние запускатели."""
    _test_scope.deny_unverified_external_operation()
    root = Path(root) if root is not None else (version_root() if versioned() else None)
    if root is None or not (root / VERSIONS).is_dir():
        return []
    protect = {v for v in (read_pointer(root), read_pointer(root, PREVIOUS)) if v}
    if versioned() and version_root() is not None and _same(version_root(), root):
        protect.add(version_dir().name)
    removed, now = [], time.time()
    others = []
    for d in (root / VERSIONS).iterdir():
        if not d.is_dir():
            continue
        if d.name.startswith(".trash-"):
            shutil.rmtree(d, ignore_errors=True)
        elif d.name.startswith((".partial-", ".setup-")):     # распаковка обновления или прерванный установщик
            try:
                if now - d.stat().st_mtime > stale_after:
                    _discard(d)
            except OSError:
                pass
        elif valid_vid(d.name) and d.name not in protect:
            others.append(d)
    others.sort(key=lambda d: (_build_of(d), d.name), reverse=True)
    room = max(0, keep - len(protect))
    for d in others[room:]:
        if in_use(d):
            continue
        if _discard(d):
            removed.append(d.name)
    for p in root.glob("CourtMonitor.old-*.exe"):
        try:
            p.unlink()
        except OSError:
            pass
    return removed


# ---------------------------------------------------------------- установка пакета
def update_launcher(root, vdir) -> bool:
    """Заменить корневой запускатель версией из пакета, если он отличается. Работающий exe в Windows нельзя
    перезаписать, но можно переименовать: новый файл рядом, прежний - в CourtMonitor.old-*.exe, новый на место."""
    _test_scope.deny_unverified_external_operation()
    root, src = Path(root), Path(vdir) / LAUNCHER_IN_VERSION
    dst = root / LAUNCHER_NAME
    if not src.is_file():
        return False
    if dst.is_file() and dst.stat().st_size == src.stat().st_size and _sha256(dst) == _sha256(src):
        return False
    tmp = root / (LAUNCHER_NAME + ".new")
    shutil.copyfile(src, tmp)
    old = None
    if dst.exists():
        old = root / f"CourtMonitor.old-{int(time.time() * 1000)}.exe"
        _retry(lambda: os.replace(dst, old))
    try:
        _retry(lambda: os.replace(tmp, dst))
    except OSError:
        # новый файл занят (проверка антивирусом и т. п.): прежний запускатель возвращается на место - корень
        # без CourtMonitor.exe оставлять нельзя (рецензия W3-A3, С4)
        if old is not None and not dst.exists():
            try:
                _retry(lambda: os.replace(old, dst))
            except OSError:
                pass
        raise
    return True


def repair_launcher(root=None):
    """Самовосстановление: в корне нет CourtMonitor.exe (прерванная замена, антивирус) - восстановить из
    CourtMonitor.exe.new, прежнего CourtMonitor.old-*.exe или из папки текущей версии (launcher\\). Возвращает
    True, если восстановлен. Вызывается при каждом запуске процесса версии (startup_guard)."""
    _test_scope.deny_unverified_external_operation()
    root = Path(root) if root is not None else (version_root() if versioned() else None)
    if root is None:
        return False
    dst = root / LAUNCHER_NAME
    if dst.exists():
        return False
    vid = read_pointer(root) or read_pointer(root, PREVIOUS)
    sources = [root / VERSIONS / vid / LAUNCHER_IN_VERSION] if vid else []      # проверен манифестом версии
    sources += sorted(root.glob("CourtMonitor.old-*.exe"), key=lambda p: p.stat().st_mtime, reverse=True)
    sources.append(root / (LAUNCHER_NAME + ".new"))                             # мог остаться недописанным
    for src in sources:
        if not src.is_file() or src.stat().st_size < 1024:
            continue
        try:
            tmp = root / (LAUNCHER_NAME + f".repair-{os.getpid()}")
            shutil.copyfile(src, tmp)
            os.replace(tmp, dst)
            _log_rollback(root, f"запускатель восстановлен из {src.name}")
            return True
        except OSError:
            continue
    return False


def _members(zf):
    """Члены архива пакета: все внутри одной папки <vid>/, без абсолютных путей и '..'. Возвращает (vid, список)."""
    names = [i for i in zf.infolist() if not i.is_dir()]
    if not names:
        raise LayoutError("пакет обновления пуст")
    tops = {i.filename.replace("\\", "/").split("/", 1)[0] for i in names}
    if len(tops) != 1:
        raise LayoutError("в пакете обновления больше одной папки")
    vid = tops.pop()
    if not valid_vid(vid):
        raise LayoutError(f"недопустимое имя папки версии в пакете: {vid!r}")
    for i in names:
        rel = i.filename.replace("\\", "/").split("/", 1)[1] if "/" in i.filename.replace("\\", "/") else ""
        if not _safe_rel(rel):
            raise LayoutError(f"недопустимый путь в пакете: {i.filename!r}")
    return vid, names


def install_package(zip_path, root=None, checks=()):
    """Установить пакет версии (CourtMonitor-win64.zip) и сделать её активной.

    Порядок (прерывание на любом шаге не ломает установку - указатель меняется последним и атомарно):
    распаковка в versions\\.partial-<vid>-<pid>, проверка манифеста (verify), проверки checks (W3-A3: схема базы
    и совместимость; функция (vdir, manifest) -> строка причины отказа или None), переименование в
    versions\\<vid>, обновление запускателя, переключение указателя. Возвращает vid."""
    _test_scope.deny_unverified_external_operation()
    import zipfile
    root = Path(root) if root is not None else default_root()
    versions = root / VERSIONS
    versions.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        vid, members = _members(zf)
        final = versions / vid
        if final.is_dir() and not verify(final):
            pass                                     # та же версия уже установлена и цела
        else:
            part = versions / f".partial-{vid}-{os.getpid()}"
            if part.exists():
                shutil.rmtree(part, ignore_errors=True)
            part.mkdir(parents=True)
            for i in members:
                rel = i.filename.replace("\\", "/").split("/", 1)[1]
                out = part / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(i) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
            bad = verify(part, vid=vid)
            if bad:
                shutil.rmtree(part, ignore_errors=True)
                raise LayoutError("пакет обновления не прошёл проверку целостности: " + "; ".join(bad[:5]))
            if final.exists() and not _discard(final):
                shutil.rmtree(part, ignore_errors=True)
                raise LayoutError(f"папка версии {vid} занята и повреждена; закройте программу и повторите")
            _retry(lambda: os.replace(part, final))
    manifest = load_manifest(final)
    for check in checks:
        why = check(final, manifest)
        if why:
            raise LayoutError(f"версия {vid} не установлена: {why}")
    update_launcher(root, final)
    switch(root, vid)
    return vid



# ---------------------------------------------------------------- откат (W3-A3)
# Файлы корня установки (контракт docs/perf/wave-3-contracts.md, раздел 11):
#   rejected         - версии, с которых выполнен откат (вручную или автоматически): обновление не ставит их снова
#                      (следующий выпуск ставится как обычно); одна строка - один vid;
#   launch-failures  - сбои при запуске: строки «<vid>\t<pid>\t<код>\t<время unix>» (ASCII). Пишут запускатель
#                      (процесс версии завершился с кодом не 0 и не SCHEMA_EXIT_CODE раньше FAST_FAIL_SECONDS) и сам
#                      процесс версии (необработанное исключение Python в первые FAST_FAIL_SECONDS, код «py»).
#                      Процесс, проработавший FAST_FAIL_SECONDS, снимает записи своей версии;
#   rollback.log     - журнал откатов (UTF-8).
REJECTED = "rejected"
FAILURES = "launch-failures"
ROLLBACK_LOG = "rollback.log"
FALLBACK_ENV = "COURTMON_FALLBACK"   # запускатель запустил previous вместо current=<vid> после сбоев (контракт)
FAST_FAIL_SECONDS = 20
AUTO_ROLLBACK_AFTER = 3              # столько сбоев подряд при запуске одной версии - переход на предыдущую
NOT_A_CRASH = (0, 75)                # 75 - db.SCHEMA_EXIT_CODE: контролируемый выход, не сбой версии
_started = time.monotonic()
_SERVICE_FLAGS = ("--mcp", "--mcp-consultant", "--mcp-flash", "--after-install", "--before-uninstall", "--demo",
                  "--smoke-exit")


def _log_rollback(root, text):
    try:
        with open(Path(root) / ROLLBACK_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


def read_rejected(root):
    try:
        text = (Path(root) / REJECTED).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()
    return {v.strip() for v in text.splitlines() if valid_vid(v.strip())}


def add_rejected(root, vid):
    if not valid_vid(vid) or vid in read_rejected(root):
        return
    try:
        with open(Path(root) / REJECTED, "a", encoding="utf-8") as f:
            f.write(vid + "\n")
    except OSError:
        pass


def record_failure(root, vid, pid=None, code="py"):
    try:
        with open(Path(root) / FAILURES, "a", encoding="ascii", errors="replace") as f:
            f.write(f"{vid}\t{pid if pid is not None else os.getpid()}\t{code}\t{int(time.time())}\n")
    except OSError:
        pass


def failures(root, vid) -> int:
    """Сколько процессов версии vid подряд (последние записи журнала сбоев) упали при запуске."""
    try:
        lines = (Path(root) / FAILURES).read_text(encoding="ascii", errors="replace").splitlines()[-200:]
    except OSError:
        return 0
    pids = set()
    for line in reversed(lines):
        parts = line.strip().split("\t")
        if len(parts) < 3 or not valid_vid(parts[0]):
            continue
        if parts[0] != vid:
            break
        if parts[2].strip().lstrip("-").isdigit() and int(parts[2]) in NOT_A_CRASH:
            continue
        pids.add(parts[1])
    return len(pids)


def clear_failures(root, vid):
    p = Path(root) / FAILURES
    try:
        lines = p.read_text(encoding="ascii", errors="replace").splitlines()
    except OSError:
        return
    keep = [ln for ln in lines if ln.split("\t", 1)[0] != vid]
    if len(keep) == len(lines):
        return
    try:
        if keep:
            tmp = p.with_name(p.name + f".tmp-{os.getpid()}")
            tmp.write_text("\n".join(keep[-200:]) + "\n", encoding="ascii", errors="replace")
            os.replace(tmp, p)
        else:
            p.unlink()
    except OSError:
        pass


def rollback(root=None, checks=(), hashes=True, reason="вручную"):
    """Откат: current := previous (с проверкой манифеста предыдущей версии и checks), previous := прежний current;
    версия, с которой выполнен откат, записывается в rejected. Возвращает (с какой vid, на какую vid).
    checks - функции (папка версии, манифест) -> причина отказа или None (например, совместимость схемы базы)."""
    _test_scope.deny_unverified_external_operation()
    root = Path(root) if root is not None else (version_root() if versioned() else default_root())
    cur, prev = read_pointer(root), read_pointer(root, PREVIOUS)
    if not prev or prev == cur:
        raise LayoutError("предыдущей версии нет: откатываться некуда")
    vdir = root / VERSIONS / prev
    bad = verify(vdir, hashes=hashes)
    if bad:
        raise LayoutError(f"предыдущая версия {prev} повреждена, откат не выполнен: " + "; ".join(bad[:3]))
    manifest = load_manifest(vdir)
    for check in checks:
        why = check(vdir, manifest)
        if why:
            raise LayoutError(f"откат на {prev} не выполнен: {why}")
    switch(root, prev)
    if cur:
        add_rejected(root, cur)
        clear_failures(root, cur)
    _log_rollback(root, f"откат {cur} -> {prev} ({reason})")
    return cur, prev


def _relaunch_window(root):
    """Окно после автоматического отката: запустить программу заново через запускатель (уже предыдущая версия) и
    завершиться. Серверы MCP не перезапускаются (их каналы stdio у Claude Desktop): следующий запуск - предыдущая."""
    if activation_allowed() is not True:
        raise LayoutError(HOLD_MESSAGE)
    import subprocess
    flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0    # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    env = {k: v for k, v in os.environ.items() if k != LAUNCHER_ENV}
    subprocess.Popen([str(Path(root) / LAUNCHER_NAME), *sys.argv[1:]], env=env, creationflags=flags,
                     close_fds=True)
    os._exit(0)


def _hold_refusal(root, reason):
    """Refuse this not-yet-started process; never terminate an existing one."""
    message = reason + " " + HOLD_MESSAGE
    if root is not None:
        _notice(root, message)
    try:
        if sys.stderr is not None:
            sys.stderr.write(message + "\n")
    except Exception:
        pass
    raise SystemExit(2)


def _held_start_failures(root, vid):
    """Read only bounded failure evidence; unknown/partial history is not zero."""
    path = Path(root) / FAILURES
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, 2)
            offset = max(0, size - 8192)
            stream.seek(offset)
            raw = stream.read(8193)
    except FileNotFoundError:
        return 0
    if len(raw) != size - offset or len(raw)>8192:
        raise LayoutError("История запуска изменилась.")
    if offset:
        _, separator, raw = raw.partition(b"\n")
        if not separator:
            raise LayoutError("Неизвестный формат истории запуска.")
    if raw and not raw.endswith(b"\n"):
        raise LayoutError("Неполная история запуска.")
    pids = set()
    for line in reversed(raw.decode("ascii").splitlines()):
        parts = line.split("\t")
        if (len(parts)!=4 or not valid_vid(parts[0]) or not parts[1].isdigit()
                or int(parts[1])<=0 or not parts[3].isdigit()
                or (parts[2]!="py" and not parts[2].lstrip("-").isdigit())):
            raise LayoutError("Неизвестный формат истории запуска.")
        if parts[0]!=vid:
            return len(pids)
        if parts[2]!="py" and int(parts[2]) in NOT_A_CRASH:
            continue
        pids.add(parts[1])
    if offset:
        raise LayoutError("Серия сбоев не подтверждена полностью.")
    return len(pids)


def startup_guard():
    """Сторож запуска процесса версии (вызывается из hold_version, только в новой раскладке):
    1) запускатель запустил эту (предыдущую) версию вместо current после повторяющихся сбоев (COURTMON_FALLBACK) -
       подтвердить откат: current := эта версия, сбойная - в rejected;
    2) окно текущей версии с повреждёнными файлами (проверка по манифесту без SHA256) - откат на previous;
    3) эта версия - current и уже AUTO_ROLLBACK_AFTER раз подряд падала при запуске - откат на previous; окно
       перезапускается через запускатель;
    4) запомнить сбой версии, если процесс упадёт с ошибкой кода (ImportError и т. п.) в первые FAST_FAIL_SECONDS;
       проработав дольше, версия считается проверенной на этом компьютере и снимает записи о своих сбоях.
    Каждый автоматический откат проходит auto_rollback_allowed (рецензия W3-A3, С1): совместимость схемы базы,
    rejected, без повторного автоматического отката, без отката проверенной версии; при сомнении - не откатывать,
    а сообщить (rollback.log и журнал действий окна)."""
    _test_scope.deny_unverified_external_operation()
    if not versioned():
        return None
    root, vid = version_root(), version_dir().name
    if activation_allowed() is not True:
        try:
            bad = os.environ.pop(FALLBACK_ENV, "")
            if bad or read_pointer(root)!=vid or Path(sys.executable).name.lower()!=exe_name(vid).lower():
                _hold_refusal(root, "Запуск не из подтверждённой текущей версии.")
            if not (version_dir()/MANIFEST).is_file() or _damaged(root,vid):
                _hold_refusal(root, "Файлы текущей версии не подтверждены.")
            if _held_start_failures(root,vid)>=AUTO_ROLLBACK_AFTER:
                _hold_refusal(root, "Повторные сбои запуска текущей версии.")
        except Exception:
            _hold_refusal(root, "Не удалось подтвердить текущую версию и историю запуска.")
        _watch_start(root,vid)
        return None
    action = None
    try:
        if repair_launcher(root):
            _notice(root, "Постоянный запускатель CourtMonitor.exe отсутствовал и восстановлен.")
    except OSError:
        pass
    bad = os.environ.pop(FALLBACK_ENV, "")
    if bad and valid_vid(bad) and bad != vid and read_pointer(root) == bad and read_pointer(root, PREVIOUS) == vid:
        action = _auto_rollback(root, bad, vid, "fallback", hashes=False,
                                why=f"запускатель запустил предыдущую версию после {AUTO_ROLLBACK_AFTER} сбоев {bad} "
                                    "при запуске")
    elif read_pointer(root) == vid and _window_mode() and _damaged(root, vid):
        action = _auto_rollback(root, vid, read_pointer(root, PREVIOUS), "damaged", why=f"файлы версии {vid} повреждены")
        if action:
            _relaunch_window(root)
    elif read_pointer(root) == vid and failures(root, vid) >= AUTO_ROLLBACK_AFTER:
        action = _auto_rollback(root, vid, read_pointer(root, PREVIOUS), "rollback",
                                why=f"{AUTO_ROLLBACK_AFTER} сбоя подряд при запуске {vid}")
        if action and _window_mode():
            _relaunch_window(root)
    _watch_start(root, vid)
    return action


AUTO_STATE = "auto-rollback.json"      # последний автоматический откат: {"from", "to", "at"}
PROVEN = "proven"                       # версии, проработавшие на этом компьютере дольше FAST_FAIL_SECONDS
NOTICES = "notices.txt"                 # сообщения для журнала действий окна (переносит updater.cleanup_old)
AUTO_ROLLBACK_CHECKS = []               # проверки целевой версии (updater: совместимость схемы базы); пусто - ленивый импорт


def _notice(root, text):
    _log_rollback(root, text)
    try:
        with open(Path(root) / NOTICES, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {text}\n")
    except OSError:
        pass


def pop_notices(root):
    """Сообщения сторожа запуска для журнала действий (читаются и удаляются)."""
    p = Path(root) / NOTICES
    try:
        text = p.read_text(encoding="utf-8")
        p.unlink()
    except (OSError, UnicodeDecodeError):
        return []
    return [ln for ln in text.splitlines() if ln.strip()]


def read_proven(root):
    try:
        return {v.strip() for v in (Path(root) / PROVEN).read_text(encoding="utf-8").splitlines() if v.strip()}
    except (OSError, UnicodeDecodeError):
        return set()


def _mark_proven(root, vid):
    clear_failures(root, vid)
    if vid in read_proven(root):
        return
    try:
        with open(Path(root) / PROVEN, "a", encoding="utf-8") as f:
            f.write(vid + "\n")
    except OSError:
        pass


def _auto_checks():
    if AUTO_ROLLBACK_CHECKS:
        return list(AUTO_ROLLBACK_CHECKS)
    try:
        from . import updater                 # лёгкий импорт (requests загружается только сетевыми функциями)
        return [updater.db_schema_check]
    except Exception:  # noqa - без проверки схемы автоматический откат не выполняется
        return None


def auto_rollback_allowed(root, bad, target, kind):
    """Можно ли автоматически перейти с bad на target. Возвращает None или причину отказа (для сообщения)."""
    if not target or target == bad:
        return "предыдущей версии нет"
    if target in read_rejected(root):
        return f"предыдущая версия {target} отменена ранее (откат с неё уже выполнялся)"
    try:
        st = json.loads((Path(root) / AUTO_STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    if st.get("to") == bad:
        return (f"версия {bad} сама установлена автоматическим откатом; второй автоматический откат подряд не "
                "выполняется - вероятен сбой окружения (рабочая папка, база, сеть), а не версии")
    if kind != "damaged" and bad in read_proven(root):
        return (f"версия {bad} уже работала на этом компьютере - сбои при запуске, вероятно, из-за окружения "
                "(рабочая папка, база, сеть), а не версии")
    return None


def _auto_rollback(root, bad, target, kind, why, hashes=True):
    """Автоматический откат с проверками (С1); при отказе - сообщение, серия сбоев снимается (без повторов)."""
    if activation_allowed() is not True:
        _notice(root, HOLD_MESSAGE)
        return None
    why_not = auto_rollback_allowed(root, bad, target, kind)
    checks = None if why_not else _auto_checks()
    if not why_not and checks is None:
        why_not = "не удалось проверить совместимость схемы базы"
    if why_not:
        _notice(root, f"Автоматический откат не выполнен ({why}): {why_not}. Если программа не запускается - "
                      "сообщите разработчику и пришлите rollback.log.")
        clear_failures(root, bad)
        return None
    try:
        rollback(root, checks=checks, hashes=hashes, reason=f"автоматически: {why}")
    except (LayoutError, OSError) as ex:
        _notice(root, f"Автоматический откат с {bad} не выполнен ({why}): {ex}")
        clear_failures(root, bad)
        return None
    try:
        (Path(root) / AUTO_STATE).write_text(json.dumps({"from": bad, "to": target, "at": int(time.time())}),
                                             encoding="utf-8")
    except OSError:
        pass
    _notice(root, f"Выполнен автоматический откат с версии {bad} на {target}: {why}.")
    return kind


def _window_mode() -> bool:
    return not any(a in _SERVICE_FLAGS for a in sys.argv[1:])


def _damaged(root, vid) -> bool:
    """Быстрая проверка своей версии при запуске окна: файлы по манифесту на месте и нужного размера (без SHA256,
    несколько миллисекунд). Нет манифеста - не проверяется (сборка вне раскладки)."""
    vdir = Path(root) / VERSIONS / vid
    if not (vdir / MANIFEST).is_file():
        return False
    bad = verify(vdir, hashes=False)
    if bad:
        _log_rollback(root, f"версия {vid} повреждена: " + "; ".join(bad[:5]))
    return bool(bad)


# Исключения, которые говорят об ошибке самой версии (код, сборка); остальные (OSError, ошибки базы, сети,
# SchemaTooNewError) - вероятно, окружение: сбоем версии не считаются, только сообщение
VERSION_ERRORS = (ImportError, SyntaxError, NameError, AttributeError)


def _watch_start(root, vid):
    import threading
    prev_hook = sys.excepthook

    def hook(tp, val, tb):
        if time.monotonic() - _started < FAST_FAIL_SECONDS:
            if isinstance(tp, type) and issubclass(tp, VERSION_ERRORS):
                record_failure(root, vid)
            else:
                _notice(root, f"Сбой при запуске версии {vid} (вероятно, окружение - сбоем версии не считается): "
                              f"{getattr(tp, '__name__', tp)}: {str(val)[:300]}")
        prev_hook(tp, val, tb)
    sys.excepthook = hook
    t = threading.Timer(FAST_FAIL_SECONDS, _mark_proven, (root, vid))
    t.daemon = True
    t.start()
