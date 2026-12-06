"""Индекс поиска по материалам дел (полнотекстовый, SQLite FTS5).

Хранится в рабочей папке программы («Индекс файлов.db»), а не в OneDrive: на каждом компьютере индекс свой и
собирается заново из привязанных папок дел и их описей (_ОПИСЬ\\опись.json) — поэтому у OneDrive не возникает
конфликтов версий, а потеря индекса ничего не стоит. Обновляются только новые и изменённые файлы; файлы, которых
больше нет, из индекса удаляются. В индекс попадают имя файла, текст (docx, pdf с текстовым слоем, html, rtf, txt,
odt) и краткое содержание с ключевыми словами из описи. Сканы без текстового слоя находятся по имени и описи.

Векторный (смысловой) поиск — следующий слой того же индекса: таблица эмбеддингов по тем же записям.
"""
import json
import os
import re
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path

TEXT_EXT = {".docx", ".pdf", ".txt", ".md", ".html", ".htm", ".rtf", ".odt"}
MAX_TEXT = 300_000
MAX_FILE = 40 * 1024 * 1024

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, folder TEXT, size INTEGER, mtime REAL, note TEXT, indexed_at TEXT);
"""
# Столбцы, добавленные W5-D (прежние версии их не знают и не трогают; INSERT OR REPLACE прежней версии обнуляет их,
# и тогда действует прежний путь): docid - rowid записи в docs, чтобы удалять её без просмотра всей таблицы docs
# (столбец path в FTS5 не индексирован: DELETE ... WHERE path = ? читает весь индекс); unread = 1 - текст файла
# прочитать не удалось (файл занят, нет библиотеки разбора, сбой чтения), файл перечитывается не раньше чем через
# UNREAD_RETRY_HOURS, а не запоминается пустым до изменения.
EXTRA_COLUMNS = (("docid", "INTEGER"), ("unread", "INTEGER"))
UNREAD_RETRY_HOURS = 6


def index_path() -> Path:
    from .paths import app_dir
    return app_dir() / "Индекс файлов.db"


def _connect(path=None):
    con = sqlite3.connect(str(path or index_path()), timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    have = {r[1] for r in con.execute("PRAGMA table_info(files)")}
    for col, typ in EXTRA_COLUMNS:
        if col not in have:
            try:
                con.execute(f"ALTER TABLE files ADD COLUMN {col} {typ}")
            except sqlite3.OperationalError as ex:   # окно и сервер MCP впервые открыли индекс одновременно
                if "duplicate column" not in str(ex).lower():
                    raise
    try:
        con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5(path UNINDEXED, name, body, "
                    "tokenize='unicode61 remove_diacritics 2')")
        fts = True
    except sqlite3.OperationalError:      # сборка SQLite без FTS5 — простой поиск по подстроке
        con.execute("CREATE TABLE IF NOT EXISTS docs (path TEXT, name TEXT, body TEXT)")
        fts = False
    con.commit()
    return con, fts


def _opis_notes(folder: Path):
    from .inbox import OPIS_JSON, service_name
    p = folder / service_name() / OPIS_JSON
    if not p.exists():
        return {}
    try:
        files = json.loads(p.read_text(encoding="utf-8")).get("files", {})
    except ValueError:
        return {}
    out = {}
    for k, v in files.items():
        note = " ".join(str(v.get(x) or "") for x in ("kind", "date", "summary", "keywords")).strip()
        if note:
            out[os.path.normcase(str(folder / k))] = note
    return out


def _drop_doc(con, key, docid):
    """Удалить запись файла из docs: по rowid (быстро), а если rowid неизвестен (запись прежней версии) или не
    совпал с путём - прежним способом, по пути."""
    if docid is not None and con.execute("DELETE FROM docs WHERE rowid = ? AND path = ?", (docid, key)).rowcount:
        return
    con.execute("DELETE FROM docs WHERE path = ?", (key,))


def _retry_due(row, now):
    """Файл, текст которого прочитать не удалось, пора перечитать (UNREAD_RETRY_HOURS после последней попытки)."""
    if not row["unread"]:
        return False
    try:
        last = datetime.strptime(row["indexed_at"] or "", "%Y-%m-%d %H:%M")
    except ValueError:
        return True
    return now - last >= timedelta(hours=UNREAD_RETRY_HOURS)


def refresh(db, case_ids=None, time_budget=180, path=None):
    """Обновить индекс по привязанным папкам действующих дел. Возвращает сведения об обновлении."""
    from .casefiles import extract
    from .inbox import bound_folders, walk_files
    con, fts = _connect(path)
    try:
        return _refresh(con, db, case_ids, time_budget, extract, bound_folders, walk_files)
    finally:
        con.close()


def _refresh(con, db, case_ids, time_budget, extract, bound_folders, walk_files):
    started = time.time()
    now = datetime.now()
    stat = {"folders": 0, "indexed": 0, "removed": 0, "unchanged": 0, "unread": 0, "stopped_by_time": False}
    folders = bound_folders(db, case_ids)
    seen = set()
    for folder in folders:
        stat["folders"] += 1
        notes = _opis_notes(folder)
        for p in walk_files(folder):
            key = str(p)
            seen.add(key)
            try:
                st = p.stat()
            except OSError:
                continue
            row = con.execute("SELECT size, mtime, note, indexed_at, docid, unread FROM files WHERE path = ?",
                              (key,)).fetchone()
            note = notes.get(os.path.normcase(key), "")
            if row and row["size"] == st.st_size and abs((row["mtime"] or 0) - st.st_mtime) < 1 \
                    and (row["note"] or "") == note and not _retry_due(row, now):
                stat["unchanged"] += 1
                continue
            if time.time() - started > time_budget:
                stat["stopped_by_time"] = True
                break
            body, unread = "", 0
            if p.suffix.lower() in TEXT_EXT and st.st_size <= MAX_FILE:
                t = extract(p)
                if t.startswith("[не удалось"):
                    unread = 1                 # имя и опись в индекс попадают, текст - при следующей попытке
                    stat["unread"] += 1
                else:
                    body = t[:MAX_TEXT]
            if row is not None:            # новый файл записи в docs не имеет (docs и files пишутся в одной транзакции)
                _drop_doc(con, key, row["docid"])
            docid = con.execute("INSERT INTO docs(path, name, body) VALUES (?, ?, ?)",
                                (key, p.name.replace("_", " "), (note + "\n" + body).strip())).lastrowid
            con.execute("INSERT OR REPLACE INTO files(path, folder, size, mtime, note, indexed_at, docid, unread) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (key, str(folder), st.st_size, st.st_mtime, note, datetime.now().strftime("%Y-%m-%d %H:%M"),
                         docid, unread))
            stat["indexed"] += 1
            if stat["indexed"] % 50 == 0:
                con.commit()
        if stat["stopped_by_time"]:
            break
    if not stat["stopped_by_time"] and case_ids is None:
        roots = [str(f) for f in folders]
        gone = [(r["path"], r["docid"]) for r in con.execute("SELECT path, docid FROM files") if r["path"] not in seen]
        for key, docid in gone:
            con.execute("DELETE FROM files WHERE path = ?", (key,))
            _drop_doc(con, key, docid)
            stat["removed"] += 1
        stat["roots"] = len(roots)
    con.commit()
    return stat


def _fts_query(q):
    stop = {"на", "в", "во", "и", "о", "об", "по", "с", "со", "к", "ко", "от", "до", "для", "не", "из", "за", "при", "а"}
    words = [w for w in re.findall(r"[0-9a-zа-яё]+", (q or "").lower().replace("ё", "е"))
             if w.isdigit() or (len(w) >= 2 and w not in stop)]
    terms = []
    for w in words[:12]:
        if w.isdigit() or len(w) <= 4:
            terms.append(f'"{w}"' + ("*" if not w.isdigit() else ""))
        else:                              # основа слова — без окончания и суффикса (поиск по формам слова)
            terms.append(f'"{w[:len(w) - 2 if len(w) < 8 else max(6, int(len(w) * 0.65))]}"*')
    return " AND ".join(terms)


def search(query, folders=None, limit=20, path=None):
    """Поиск по индексу: [{file, folder, snippet}]. folders — ограничить папками (список путей)."""
    con, fts = _connect(path)
    try:
        return _search(con, fts, query, folders, limit)
    finally:
        con.close()


def _search(con, fts, query, folders, limit):
    pref = [str(Path(f)) for f in folders] if folders else None
    out, seen = [], set()
    if fts:
        fq = _fts_query(query)
        if not fq:
            return []
        rows = con.execute("SELECT path, snippet(docs, 2, '«', '»', '…', 14) AS snip, "
                           "snippet(docs, 1, '«', '»', '…', 8) AS nsnip FROM docs WHERE docs MATCH ? "
                           "ORDER BY bm25(docs, 0, 5.0, 1.0) LIMIT ?", (fq, limit * 5 if pref else limit)).fetchall()
    else:
        like = "%" + (query or "").strip() + "%"
        rows = con.execute("SELECT path, substr(body, 1, 200) AS snip, name AS nsnip FROM docs "
                           "WHERE name LIKE ? OR body LIKE ? LIMIT ?", (like, like, limit * 5)).fetchall()
    for r in rows:
        if r["path"] in seen:
            continue
        if pref and not any(os.path.normcase(r["path"]).startswith(os.path.normcase(p) + os.sep) for p in pref):
            continue
        seen.add(r["path"])
        f = con.execute("SELECT folder FROM files WHERE path = ?", (r["path"],)).fetchone()
        out.append({"file": r["path"], "folder": f["folder"] if f else "",
                    "snippet": (r["snip"] or r["nsnip"] or "").replace("\n", " ").strip()})
        if len(out) >= limit:
            break
    return out
