"""Перенос рабочей папки программы (база, журналы, резервные копии, «Дела» и т. п.) в другое место —
например, из «Документы» в OneDrive на диск D, чтобы OneDrive не выгружал в облако базу и журналы при каждом
изменении.

Где находится рабочая папка, записано вне неё — в %LOCALAPPDATA%\\CourtMonitor\\home.txt (у каждого компьютера своя).
Перенос выполняется при запуске программы, до открытия базы: копирование → сверка (число и размеры файлов) →
запись нового расположения → замена путей в базе (папка для дел, резервные копии, сохранённые акты, папки дел
внутри рабочей папки) → удаление прежней папки. Если прежнюю папку удалить не удалось (файл занят), она
остаётся — программа работает уже из новой.
"""
import json
import os
import shutil
import sqlite3
import time
from pathlib import Path

from . import personal_test_scope as _test_scope

MCP_FLAGS = ("--mcp", "--mcp-consultant", "--mcp-flash")
WAIT_WINDOWS_S = 15        # прежнее окно после перезапуска завершается не мгновенно
LOCK_TIMEOUT_S = 5         # запрет записи (BEGIN IMMEDIATE) на прежней базе на время копирования
DB_NAME = "court_monitor.db"
# база и её служебные файлы: копируются не как файлы, а через sqlite3 backup API (W6-A, переходящая задача №16)
DB_FILES = (DB_NAME, DB_NAME + "-wal", DB_NAME + "-shm", DB_NAME + "-journal")
BACKUP_PAGES = 4096        # страниц за шаг копирования базы (16 МБ при странице 4 КБ)
BACKUP_TIMEOUT_S = 1800    # предел копирования базы: база в несколько ГБ на медленном диске


def config_dir() -> Path:
    if _test_scope.enabled():
        return _test_scope.test_data_root()
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "CourtMonitor"


def pointer_file() -> Path:
    return config_dir() / "home.txt"


def plan_file() -> Path:
    return config_dir() / "перенос.json"


def custom_home():
    """Расположение рабочей папки, выбранное пользователем (или None)."""
    if _test_scope.enabled():
        return _test_scope.test_data_root()
    try:
        p = Path(pointer_file().read_text(encoding="utf-8").strip())
        return p if str(p) and p.exists() else None
    except OSError:
        return None


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def check_target(src: Path, dst: Path):
    """Проверка до перезапуска. Возвращает текст ошибки или ''."""
    if _test_scope.enabled():
        return "Перенос рабочей папки отключён в персональной тестовой версии."
    src, dst = Path(src), Path(dst)
    if not dst.is_absolute():
        return "Укажите полный путь новой папки."
    if dst.resolve() == src.resolve():
        return "Это и есть текущая рабочая папка."
    if _inside(dst, src):
        return "Новая папка не может находиться внутри текущей рабочей папки."
    if dst.exists() and any(dst.iterdir()):
        return f"Папка {dst} не пуста — выберите пустую папку или новую."
    need = sum(f.stat().st_size for f in src.rglob("*") if f.is_file())
    try:
        anchor = next(p for p in [dst, *dst.parents] if p.exists())
        free = shutil.disk_usage(anchor).free
    except (StopIteration, OSError):
        return f"Диск для папки {dst} недоступен."
    if free < need * 1.1 + 50 * 2**20:
        return f"На диске недостаточно места: нужно {need / 2**20:.0f} МБ, свободно {free / 2**20:.0f} МБ."
    return ""


def other_processes(me=None):
    """Другие процессы программы на этом компьютере (кроме этого процесса, его родителей - запускателя - и его
    дочерних): [(pid, "mcp" | "app")]. Серверы для Claude Desktop держат открытой базу рабочей папки: пока они
    работают, перенос нельзя выполнять (их записи после копирования ушли бы в прежнюю базу). Без psutil - []."""
    _test_scope.deny_unverified_external_operation()
    try:
        import psutil
    except ImportError:
        return []
    me = me or os.getpid()
    skip = {me}
    try:
        cur = psutil.Process(me)
        skip |= {p.pid for p in cur.parents()}
        skip |= {p.pid for p in cur.children(recursive=True)}
    except psutil.Error:
        pass
    out = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            info = p.info
        except psutil.Error:
            continue
        if info["pid"] in skip:
            continue
        name = (info.get("name") or "").lower()
        cmd = [str(x) for x in (info.get("cmdline") or [])]
        head = " ".join(cmd[:3]).lower()
        ours = (name.startswith("courtmonitor") and not name.startswith("courtmonitorsetup")) or \
            ("courtmon" in head or "main.py" in head and "court" in head)
        if not ours:
            continue
        if any(a in MCP_FLAGS for a in cmd[1:]):
            out.append((info["pid"], "mcp"))
        elif name.startswith("courtmonitor") and not name.startswith("courtmonitorsetup"):
            out.append((info["pid"], "app"))
    return out


def busy_text(others):
    """Сообщение пользователю, если перенос нельзя выполнять из-за других процессов программы, или ""."""
    if not others:
        return ""
    mcp = sum(1 for _p, k in others if k == "mcp")
    app = len(others) - mcp
    what = []
    if mcp:
        what.append(f"серверы для Claude Desktop ({mcp})")
    if app:
        what.append(f"другие копии программы ({app})")
    return ("Сейчас работают " + " и ".join(what) + ": они держат открытой базу в прежней папке, и их записи после "
            "переноса были бы потеряны. Закройте Claude Desktop полностью (значок в трее - Quit) и другие окна "
            "программы, затем повторите перенос.")


def _wait_others(timeout=WAIT_WINDOWS_S, me=None):
    """Другие процессы программы при запуске переноса: серверы MCP - сразу; окна (прежняя копия после
    перезапуска) - ждём их завершения до timeout секунд."""
    deadline = time.monotonic() + timeout
    while True:
        others = other_processes(me)
        if not others or any(k == "mcp" for _p, k in others) or time.monotonic() >= deadline:
            return others
        time.sleep(0.5)


def _lock_exclusive(db_file: Path):
    """Соединение с транзакцией записи на прежней базе (BEGIN IMMEDIATE: запись другими процессами на время
    копирования невозможна, чтение - можно) или None (базы нет). Не удалось за LOCK_TIMEOUT_S -
    sqlite3.OperationalError.

    Прежде здесь был BEGIN EXCLUSIVE и копирование файла базы целиком. На Windows SQLite блокирует байты файла
    за отметкой 1 ГБ (страница блокировок), и чтение файла базы больше 1 ГБ упиралось в эту блокировку - перенос
    не выполнялся (W6-A, переходящая задача №16). Теперь база копируется через sqlite3 backup API отдельным
    соединением для чтения (_copy_db), которое страницу блокировок не читает; EXCLUSIVE запретил бы и это чтение."""
    if not db_file.exists():
        return None
    con = sqlite3.connect(str(db_file), timeout=LOCK_TIMEOUT_S, isolation_level=None)
    try:
        try:
            con.execute("PRAGMA wal_checkpoint(TRUNCATE)")    # журнал WAL - в основной файл до копирования
        except sqlite3.Error:
            pass
        con.execute("BEGIN IMMEDIATE")
    except Exception:
        con.close()
        raise
    return con


def _copy_db(src_db: Path, dst_db: Path, timeout=BACKUP_TIMEOUT_S):
    """Копия базы через sqlite3 backup API (согласованный снимок, включая записи журнала WAL) и проверка копии:
    то же число страниц и PRAGMA quick_check = ok. Ошибка - OSError (перенос не выполняется, программа работает
    из прежней папки). Копируется порциями BACKUP_PAGES страниц; дольше timeout секунд - ошибка, а не ожидание
    без конца (backup повторяет шаг при занятой базе)."""
    deadline = time.monotonic() + timeout

    def progress(_status, _remaining, _total):
        if time.monotonic() > deadline:
            raise TimeoutError(f"копирование базы не завершилось за {timeout} с")

    src_con = sqlite3.connect(str(src_db), timeout=LOCK_TIMEOUT_S)
    try:
        dst_con = sqlite3.connect(str(dst_db))
        try:
            src_con.backup(dst_con, pages=BACKUP_PAGES, progress=progress)
            want = src_con.execute("PRAGMA page_count").fetchone()[0]
            got = dst_con.execute("PRAGMA page_count").fetchone()[0]
            check = dst_con.execute("PRAGMA quick_check").fetchone()[0]
        finally:
            dst_con.close()
    except (sqlite3.Error, TimeoutError) as ex:
        raise OSError(f"не удалось скопировать базу: {ex}") from ex
    finally:
        src_con.close()
    if got != want or check != "ok":
        raise OSError(f"копия базы не совпала с прежней (страниц {got} из {want}, проверка: {check})")


def _skip_db_files(src: Path):
    """Для shutil.copytree: база и её служебные файлы в корне рабочей папки копируются отдельно (_copy_db)."""
    root = os.path.normcase(os.path.abspath(str(src)))
    names_db = {n.lower() for n in DB_FILES}

    def ignore(folder, names):
        if os.path.normcase(os.path.abspath(str(folder))) != root:
            return []
        return [n for n in names if n.lower() in names_db]
    return ignore


def schedule(src: Path, dst: Path):
    _test_scope.deny_unverified_external_operation()
    config_dir().mkdir(parents=True, exist_ok=True)
    plan_file().write_text(json.dumps({"from": str(src), "to": str(dst)}, ensure_ascii=False), encoding="utf-8")


def _swap(value: str, src: str, dst: str) -> str:
    """Путь внутри прежней папки → тот же путь внутри новой (разделители \\ и / учитываются)."""
    if not value:
        return value
    for a, b in ((src, dst), (src.replace("\\", "/"), dst.replace("\\", "/"))):
        if value.lower() == a.lower():
            return b
        for sep in ("\\", "/"):
            if value.lower().startswith((a + sep).lower()):
                return b + value[len(a):]
    return value


def rewrite_paths(db_file: Path, src: Path, dst: Path) -> int:
    """Пути к файлам внутри рабочей папки, сохранённые в базе, — на новое расположение."""
    _test_scope.deny_unverified_external_operation()
    s, d = str(src), str(dst)
    con = sqlite3.connect(str(db_file), timeout=30)
    n = 0
    try:
        for key in ("cases_dir", "backup_dir"):
            row = con.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            if row and row[0] and _swap(row[0], s, d) != row[0]:
                con.execute("UPDATE settings SET value = ? WHERE key = ?", (_swap(row[0], s, d), key)); n += 1
        for table, col in (("acts", "saved_path"), ("cases", "folder"), ("case_folders", "path")):
            try:
                rows = con.execute(f"SELECT id, {col} FROM {table} WHERE {col} IS NOT NULL AND {col} != ''").fetchall()
            except sqlite3.Error:
                continue
            for rid, v in rows:
                nv = _swap(v, s, d)
                if nv != v:
                    con.execute(f"UPDATE {table} SET {col} = ? WHERE id = ?", (nv, rid)); n += 1
        con.commit()
    finally:
        con.close()
    return n


def _inventory(root: Path):
    return {str(f.relative_to(root)).lower(): f.stat().st_size for f in root.rglob("*") if f.is_file()}


def apply_pending():
    """При запуске (до открытия базы): выполнить запланированный перенос. Возвращает текст для пользователя
    или ''."""
    if _test_scope.enabled():
        return ""  # never read, consume or apply a stable or test move plan
    pf = plan_file()
    if not pf.exists():
        return ""
    try:
        plan = json.loads(pf.read_text(encoding="utf-8"))
        src, dst = Path(plan["from"]), Path(plan["to"])
    except (OSError, ValueError, KeyError):
        pf.unlink(missing_ok=True)
        return ""
    pf.unlink(missing_ok=True)
    if not src.exists():
        return f"Перенос рабочей папки не выполнен: папка {src} не найдена."
    others = _wait_others()
    if others:
        return f"Перенос рабочей папки в {dst} не выполнен. " + busy_text(others) + f" Программа работает из {src}."
    lock = None
    try:
        try:
            lock = _lock_exclusive(src / DB_NAME)
        except sqlite3.Error as ex:
            raise OSError(f"база занята другим процессом ({ex}); закройте Claude Desktop и повторите перенос") from ex
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, dirs_exist_ok=True, ignore=_skip_db_files(src))
        if lock is not None:
            _copy_db(src / DB_NAME, dst / DB_NAME)
        a, b = _inventory(src), _inventory(dst)
        skip = {n.lower() for n in DB_FILES}             # база сверена в _copy_db (страницы и quick_check)
        missing = [k for k, size in a.items() if b.get(k) != size and not k.endswith(".tmp") and k not in skip]
        if missing:
            raise OSError(f"не совпали файлы после копирования: {', '.join(missing[:5])}")
        db_file = dst / DB_NAME
        if db_file.exists():
            rewrite_paths(db_file, src, dst)               # новая база: блокировка прежней не мешает
        # Блокировка прежней базы держится до записи указателя (рецензия W6-A, С2): сервер MCP, запущенный во время
        # переноса, не может записать в прежнюю базу то, что потом потеряется. Перед записью указателя - повторная
        # проверка процессов программы: если появились, перенос отменяется, указатель не меняется.
        others = other_processes()
        if others:
            raise OSError("во время переноса запустились другие процессы программы. " + busy_text(others))
        config_dir().mkdir(parents=True, exist_ok=True)
        pointer_file().write_text(str(dst), encoding="utf-8")
    except Exception as ex:  # noqa — при любой ошибке программа продолжает работать из прежней папки
        return f"Перенос рабочей папки в {dst} не выполнен: {ex}. Программа работает из прежней папки {src}."
    finally:
        if lock is not None:
            try:
                lock.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            lock.close()
    left = ""
    try:
        shutil.rmtree(src)
    except OSError:
        left = (f" Прежняя папка {src} удалена не полностью (файлы заняты другой программой, например Claude "
                "Desktop) — удалите её вручную после перезапуска Claude Desktop.")
    return f"Рабочая папка программы перенесена: {dst}.{left}"
