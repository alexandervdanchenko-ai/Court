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
from pathlib import Path


def config_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / ".local" / "share")
    return Path(base) / "CourtMonitor"


def pointer_file() -> Path:
    return config_dir() / "home.txt"


def plan_file() -> Path:
    return config_dir() / "перенос.json"


def custom_home():
    """Расположение рабочей папки, выбранное пользователем (или None)."""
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


def schedule(src: Path, dst: Path):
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
    try:
        dst.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src, dst, dirs_exist_ok=True)
        a, b = _inventory(src), _inventory(dst)
        missing = [k for k, size in a.items() if b.get(k) != size and not k.endswith(".tmp")]
        if missing:
            raise OSError(f"не совпали файлы после копирования: {', '.join(missing[:5])}")
        db_file = dst / "court_monitor.db"
        if db_file.exists():
            rewrite_paths(db_file, src, dst)
    except Exception as ex:  # noqa — при любой ошибке программа продолжает работать из прежней папки
        return f"Перенос рабочей папки в {dst} не выполнен: {ex}. Программа работает из прежней папки {src}."
    config_dir().mkdir(parents=True, exist_ok=True)
    pointer_file().write_text(str(dst), encoding="utf-8")
    left = ""
    try:
        shutil.rmtree(src)
    except OSError:
        left = (f" Прежняя папка {src} удалена не полностью (файлы заняты другой программой, например Claude "
                "Desktop) — удалите её вручную после перезапуска Claude Desktop.")
    return f"Рабочая папка программы перенесена: {dst}.{left}"
