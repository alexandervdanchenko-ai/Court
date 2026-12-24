"""Совместная работа на нескольких компьютерах: синхронизация базы через общую папку (OneDrive).

Устройство (подробно — docs/sync-design.md):
* каждое изменение синхронизируемых таблиц фиксируется триггерами SQLite в локальной очереди sync_outbox — так
  учитываются изменения из любой части программы, в том числе из сервера для Claude Desktop;
* фоновая служба программы переносит очередь в собственный журнал компьютера <папка>/journal/<узел>.jsonl
  (в каждый файл пишет только один компьютер, поэтому у OneDrive не возникает конфликтов версий) и применяет
  новые записи из журналов других компьютеров;
* у каждой записи — глобальный идентификатор gid; для сведений с сайтов судов и справочников он вычисляется из
  естественного ключа (ссылка на дело, ключ события, номер обращения…), поэтому одно и то же дело, добавленное
  на двух компьютерах, становится одной записью;
* при одновременной правке одного поля побеждает более позднее изменение (часы — гибридные: время компьютера,
  но не меньше последнего увиденного); удаление фиксируется «надгробием»;
* строки журнала шифруются (AES-GCM) ключом из общей парольной фразы; фраза в облако не передаётся;
* пароли, токены и прочие личные настройки не синхронизируются; пути к папкам дел передаются относительно
  «Папки для дел», поэтому у каждого компьютера свой путь к одной и той же папке OneDrive;
* все компьютеры равноправны. Telegram допускает получение сообщений бота только одним экземпляром, поэтому
  ботом автоматически управляет один из включённых компьютеров (если он выключен — через несколько минут бот
  переходит к другому). Плановые проверки и утренняя сводка выполняются одним компьютером: остальные видят его
  заявку в общей папке и пропускают проверку.
"""
import base64
import hashlib
import heapq
import json
import os
import re
import secrets
import socket
import sqlite3
import time
import uuid
from pathlib import Path

NS = uuid.UUID("5b1e8f8e-4c1a-4f0e-9a51-6f3e3c9d2a10")
DIR_NAME = "CourtMonitor-sync"
ALIVE = 600              # компьютер считается включённым, если его отметка не старше 10 минут
GRACE = 150              # после запуска компьютер не забирает бота, пока не увидит отметки остальных
SETTLE = 90              # ожидание заявок других компьютеров на плановую проверку или сводку, с
PENDING_DAYS = 7         # отложенные записи старше этого срока не удаляются: о них предупреждает журнал и сводка
CHUNK_LINES = 10000      # порция применения записей чужих журналов: не больше строк...
CHUNK_BYTES = 16 << 20   # ...и байт; записи порции и смещения журналов фиксируются одной транзакцией. Размер по
                         # замеру рецензии: при 2000 строк / 4 МБ запись на диск x5 и время +25-30% (повторная запись
                         # страниц индексов в каждой транзакции), при 10000 / 16 МБ время на уровне прежнего кода
READ_BLOCK = 1 << 20     # блок чтения файла журнала
WARN_EVERY = 86400       # предупреждение о давно отложенных записях - не чаще раза в сутки
ROLE_WAIT = ":role-wait"  # ненулевой host останавливает бот на неназначенном узле, пока живых кандидатов нет

# Общие настройки (остальные — личные для компьютера: пароли, токены входа, пути, окна и т. п.)
SHARED_SETTINGS = ("check_times", "summary_time", "summary_enabled", "tg_client_notify", "auto_chain", "tg_token",
                   "tg_proxy", "tg_api_base", "tg_pair_code", "cal_feed_gist", "cal_feed_login", "cal_feed_full",
                   "kartoteki_learned", "ai_custom_tasks", "rep_diploma", "mobile_gist_enabled", "mobile_gist",
                   "mobile_login", "tg_greeting", "web_url", "web_url_at", "web_stable_url", "web_gist", "web_gist_owner", "web_pages_url", "cf_token",
                   "cf_account", "cf_script")

# Таблицы в порядке зависимостей. nat — естественный ключ (из него вычисляется gid); fk — ссылки на другие таблицы;
# paths — пути к файлам; skip_upd — поля, изменение которых само по себе не передаётся.
TABLES = {
    "courts": {"nat": ("name",)},
    "cases": {"nat": None, "fk": {"court_id": "courts"}, "paths": ("folder",), "skip_upd": ("updated_at",)},
    "case_folders": {"nat": ("case_id", "path"), "fk": {"case_id": "cases"}, "paths": ("path",)},
    "events": {"nat": ("case_id", "fingerprint"), "fk": {"case_id": "cases"}},
    "changes": {"nat": ("case_id", "detected_at", "description"), "fk": {"case_id": "cases"}},
    "case_groups": {"nat": ("name",)},
    "case_group_members": {"nat": ("group_id", "case_id"), "fk": {"group_id": "case_groups", "case_id": "cases"}},
    "hearing_plan": {"nat": None, "fk": {"case_id": "cases"}},
    "acts": {"nat": ("case_id", "url"), "fk": {"case_id": "cases"}, "paths": ("saved_path",)},
    "writs": {"nat": ("case_id", "site_key"), "fk": {"case_id": "cases"}},
    "deadlines": {"nat": ("case_id", "kind", "title", "base_date"), "fk": {"case_id": "cases"}},
    "saved_searches": {"nat": None},
    "remote_commands": {"nat": None},
    "case_parties": {"nat": None, "fk": {"case_id": "cases"}},
    "case_money": {"nat": None, "fk": {"case_id": "cases"}},
    "case_money_calc": {"nat": ("case_id",), "fk": {"case_id": "cases"}},
    "case_money_received": {"nat": None, "fk": {"case_id": "cases"}},
    "deleted_cases": {"nat": ("case_key",)},
    "gas_appeals": {"nat": ("number",), "fk": {"case_id": "cases"}},
    "gas_log": {"nat": ("appeal_id", "detected_at", "text"), "fk": {"appeal_id": "gas_appeals"}},
    "mos_lk": {"nat": ("kind", "ext_id"), "fk": {"case_id": "cases"}},
    "mos_lk_log": {"nat": ("item_id", "detected_at", "text"), "fk": {"item_id": "mos_lk"}},
    "court_phonebook": {"nat": ("court_id",), "fk": {"court_id": "courts"}},
    "tg_users": {"nat": ("user_id",)},
    "tg_groups": {"nat": ("chat_id",)},
    "tg_invites": {"nat": ("code",)},
    "settings": {"nat": ("key",)},
}
SURROGATE = {"id"}       # локальные счётчики — не передаются

LOCAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS sync_flags (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS sync_outbox (id INTEGER PRIMARY KEY, tbl TEXT, rid INTEGER, col TEXT, gid TEXT);
CREATE TABLE IF NOT EXISTS sync_meta (tbl TEXT, gid TEXT, col TEXT, ts INTEGER, node TEXT, PRIMARY KEY (tbl, gid, col));
CREATE TABLE IF NOT EXISTS sync_peers (node TEXT PRIMARY KEY, offset INTEGER NOT NULL DEFAULT 0, name TEXT, seen TEXT);
CREATE TABLE IF NOT EXISTS sync_pending (id INTEGER PRIMARY KEY, entry TEXT, added REAL, first REAL);
CREATE TABLE IF NOT EXISTS sync_conflicts (id INTEGER PRIMARY KEY, tbl TEXT, gid TEXT, col TEXT, lost TEXT, won TEXT,
                                           node TEXT, at TEXT);
"""


class SyncError(Exception):
    pass


# ---------------------------------------------------------------- схема и триггеры
def _cols(conn, t):
    return [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]


def install(conn):
    """Служебные таблицы, столбцы gid и триггеры (идемпотентно; триггеры пересоздаются при изменении состава полей)."""
    conn.executescript(LOCAL_SCHEMA)
    _migrate_pending(conn)
    for t in TABLES:
        cols = _cols(conn, t)
        if not cols:
            continue
        if "gid" not in cols:
            try:
                conn.execute(f"ALTER TABLE {t} ADD COLUMN gid TEXT")
            except sqlite3.OperationalError as ex:   # другой процесс (окно, сервер MCP) успел добавить столбец
                if "duplicate column" not in str(ex).lower():
                    raise
        conn.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {t}_gid ON {t}(gid)")
    conn.commit()
    # Проверка подписи, удаление и создание триггеров, запись подписи - одна транзакция записи: процесс другой версии
    # (окно обновлено, сервер MCP ещё старый) не может вклиниться между DROP и CREATE, поэтому не остаются триггеры
    # с чужим составом полей при «нашей» подписи; при сбое на середине триггеры прежние, а не частично удалённые.
    conn.execute("BEGIN IMMEDIATE")
    try:
        _install_triggers(conn)
    except BaseException:
        conn.rollback()
        raise
    conn.commit()


def _install_triggers(conn):
    sig = []
    for t in TABLES:
        cols = _cols(conn, t)
        if cols:
            sig.append(t + ":" + ",".join(cols))
    sig.append("shared:" + ",".join(SHARED_SETTINGS))
    sig = hashlib.sha1("|".join(sig).encode()).hexdigest()
    row = conn.execute("SELECT v FROM sync_flags WHERE k = 'sig'").fetchone()
    if row and row[0] == sig:
        return
    for (name,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND name LIKE 'sync\\_%' ESCAPE '\\'").fetchall():
        conn.execute(f"DROP TRIGGER IF EXISTS {name}")
    when = ("EXISTS (SELECT 1 FROM sync_flags WHERE k = 'on') AND NOT EXISTS (SELECT 1 FROM sync_flags WHERE k = 'applying')")
    shared = ", ".join(f"'{k}'" for k in SHARED_SETTINGS)
    for t, spec in TABLES.items():
        cols = _cols(conn, t)
        if not cols:
            continue
        w_new = when + (f" AND NEW.key IN ({shared})" if t == "settings" else "")
        w_old = when + (f" AND OLD.key IN ({shared})" if t == "settings" else "")
        conn.execute(f"CREATE TRIGGER sync_{t}_ins AFTER INSERT ON {t} WHEN {w_new} BEGIN "
                     f"INSERT INTO sync_outbox(tbl, rid, col) VALUES ('{t}', NEW.rowid, '*'); END")
        upd = [c for c in cols if c not in ("gid", *SURROGATE, *spec.get("skip_upd", ()))]
        body = " ".join(f"INSERT INTO sync_outbox(tbl, rid, col) SELECT '{t}', NEW.rowid, '{c}' WHERE OLD.{c} IS NOT NEW.{c};"
                        for c in upd)
        conn.execute(f"CREATE TRIGGER sync_{t}_upd AFTER UPDATE ON {t} WHEN {w_new} BEGIN {body} END")
        conn.execute(f"CREATE TRIGGER sync_{t}_del AFTER DELETE ON {t} WHEN {w_old} BEGIN "
                     f"INSERT INTO sync_outbox(tbl, rid, col, gid) VALUES ('{t}', OLD.rowid, '-', OLD.gid); END")
    conn.execute("INSERT INTO sync_flags(k, v) VALUES ('sig', ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (sig,))


def _migrate_pending(conn):
    """Столбец first (время первого откладывания записи) в sync_pending у баз прежних версий. Столбец added
    по-прежнему обновляется при каждой попытке применения - как в прежних версиях (их код его использует)."""
    if "first" not in _cols(conn, "sync_pending"):
        conn.execute("ALTER TABLE sync_pending ADD COLUMN first REAL")
        conn.execute("UPDATE sync_pending SET first = added WHERE first IS NULL")
        conn.commit()


def _flag(conn, k, default=None):
    r = conn.execute("SELECT v FROM sync_flags WHERE k = ?", (k,)).fetchone()
    return r[0] if r else default


def _set_flag(conn, k, v):
    if v is None:
        conn.execute("DELETE FROM sync_flags WHERE k = ?", (k,))
    else:
        conn.execute("INSERT INTO sync_flags(k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", (k, str(v)))


def enabled(db):
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        return False
    return _flag(db.conn, "on") is not None


def _require_legacy_export(conn):
    """No plaintext initial dump/outbox without an enabled legacy desktop sync."""
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise SyncError("Устаревшая синхронизация недоступна в коммерческой версии.")
    if _flag(conn, "on") is None:
        raise SyncError("Сначала включите совместную работу на этом компьютере.")


# ---------------------------------------------------------------- узел, часы, шифрование
def node_id(db):
    n = db.get_setting("sync_node", "")
    if not n:
        n = secrets.token_hex(6)
        db.set_setting("sync_node", n)
    return n


def node_name(db):
    return db.get_setting("sync_name", "") or socket.gethostname()


def _clock(conn, seen=0):
    """Гибридные часы, мс: не меньше текущего времени и больше последнего выданного или увиденного значения."""
    last = int(_flag(conn, "clock", 0) or 0)
    ts = max(int(time.time() * 1000), last + 1, seen + 1 if seen else 0)
    _set_flag(conn, "clock", ts)
    return ts


def _observe(conn, ts):
    if ts > int(_flag(conn, "clock", 0) or 0):
        _set_flag(conn, "clock", ts)


def derive_key(passphrase: str) -> bytes:
    if len(passphrase or "") < 8:
        raise SyncError("Парольная фраза для синхронизации — не короче 8 символов.")
    return hashlib.scrypt(passphrase.encode("utf-8"), salt=b"CourtMonitor-sync-v1", n=2 ** 14, r=8, p=1, dklen=32)


def _aes(key):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(key)


def seal(key, obj) -> str:
    nonce = os.urandom(12)
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(nonce + _aes(key).encrypt(nonce, data, None)).decode("ascii")


def unseal(key, line: str):
    raw = base64.b64decode(line)
    return json.loads(_aes(key).decrypt(raw[:12], raw[12:], None).decode("utf-8"))


# ---------------------------------------------------------------- общая папка
def root(db) -> Path:
    base = (db.get_setting("sync_dir", "") or "").strip()
    if not base:
        raise SyncError("Не указана общая папка для синхронизации.")
    p = Path(base)
    if p.name != DIR_NAME:
        p = p / DIR_NAME
    return p


def check_key(path: Path, key: bytes):
    """Проверка парольной фразы по контрольному файлу; при первом подключении файл создаётся."""
    f = path / "key.check"
    if f.exists():
        try:
            if unseal(key, f.read_text(encoding="ascii").strip()).get("check") != "CourtMonitor":
                raise ValueError
        except Exception:  # noqa
            raise SyncError("Парольная фраза не совпадает с той, что задана на других компьютерах.")
    else:
        path.mkdir(parents=True, exist_ok=True)
        f.write_text(seal(key, {"check": "CourtMonitor"}), encoding="ascii")


# ---------------------------------------------------------------- идентификаторы и значения
def _norm_url(u):
    return re.sub(r"[#].*$", "", (u or "").strip().lower().replace("http://", "https://")).rstrip("/")


def _row(conn, t, rid):
    return conn.execute(f"SELECT rowid AS _rid, * FROM {t} WHERE rowid = ?", (rid,)).fetchone()


def ensure_gid(conn, t, rid):
    """gid строки (вычисляется и записывается при первом обращении)."""
    r = _row(conn, t, rid)
    if r is None:
        return None
    if r["gid"]:
        return r["gid"]
    spec = TABLES[t]
    gid = None
    if t == "cases":
        if r["url"]:
            gid = str(uuid.uuid5(NS, "cases|url|" + _norm_url(r["url"])))
        elif r["number"] and r["court_id"]:
            cg = ensure_gid(conn, "courts", r["court_id"])
            num = re.sub(r"\s+", "", r["number"].split("~")[0].lower())
            gid = str(uuid.uuid5(NS, f"cases|num|{cg}|{num}"))
    elif spec["nat"]:
        parts = []
        for c in spec["nat"]:
            v = r[c]
            ref = spec.get("fk", {}).get(c)
            if ref and v is not None:
                v = ensure_gid(conn, ref, v)
            parts.append("" if v is None else str(v))
        gid = str(uuid.uuid5(NS, t + "|" + "|".join(parts)))
    gid = gid or uuid.uuid4().hex
    other = conn.execute(f"SELECT rowid FROM {t} WHERE gid = ?", (gid,)).fetchone()
    if other is not None and other[0] != rid:
        gid = uuid.uuid4().hex                     # совпадение естественного ключа у разных строк — новый gid
    conn.execute(f"UPDATE {t} SET gid = ? WHERE rowid = ?", (gid, rid))
    return gid


def _cases_root():
    from .paths import cases_root
    return cases_root()


def _onedrive_roots():
    return [Path(os.environ[k]) for k in ("OneDriveCommercial", "OneDrive", "OneDriveConsumer") if os.environ.get(k)]


def path_out(v):
    if not v:
        return v
    p = Path(v)
    for tag, base in [("@cases", _cases_root())] + [("@onedrive", b) for b in _onedrive_roots()]:
        try:
            return f"{tag}/" + p.resolve().relative_to(base.resolve()).as_posix()
        except (ValueError, OSError):
            continue
    return v


def path_in(v):
    if not v or not isinstance(v, str) or not v.startswith("@"):
        return v
    tag, _, rel = v.partition("/")
    base = _cases_root() if tag == "@cases" else (_onedrive_roots() or [None])[0]
    return str(Path(base) / Path(rel)) if base else rel


def _out_value(conn, t, col, v):
    spec = TABLES[t]
    ref = spec.get("fk", {}).get(col)
    if ref and v is not None:
        return ensure_gid(conn, ref, v)
    if col in spec.get("paths", ()):
        return path_out(v)
    return v


class Unresolved(Exception):
    pass


class NewerColumns(Unresolved):
    """Запись журнала более новой версии программы на другом компьютере: в ней есть столбцы, которых в этой базе ещё
    нет (расширяющая миграция, контракт волны 3, раздел 11.1). Запись откладывается целиком (sync_pending, позиция
    журнала сдвигается только вместе с ней) и применяется после обновления этого компьютера; значения не теряются."""


def _in_value(conn, t, col, v):
    spec = TABLES[t]
    ref = spec.get("fk", {}).get(col)
    if ref and v is not None:
        r = conn.execute(f"SELECT rowid FROM {ref} WHERE gid = ?", (v,)).fetchone()
        if r is None:
            raise Unresolved(f"{ref}:{v}")
        return r[0]
    if col in spec.get("paths", ()):
        return path_in(v)
    return v


def _empty(v):
    return v is None or v == ""


# ---------------------------------------------------------------- выгрузка своих изменений
def _journal(rootp: Path, node: str) -> Path:
    d = rootp / "journal"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{node}.jsonl"


def _entry(conn, t, r, cols, ts, node, initial=False):
    vals = {}
    for c in cols:
        if c in SURROGATE or c in ("gid", "_rid"):
            continue
        vals[c] = _out_value(conn, t, c, r[c])
    if t == "settings" and "value" in vals:
        from . import secretstore as SS
        if SS.is_secret(r["key"]):
            # токен бота и т. п. хранится зашифрованным ключом этого компьютера (DPAPI); в журнал синхронизации
            # (он сам зашифрован общим ключом) передаётся исходное значение. Если расшифровать нельзя (база с
            # другого компьютера) — значение не передаётся, чтобы не стереть его у остальных.
            plain = SS.unprotect(r["value"])
            if plain == "" and r["value"] not in (None, ""):  # unavailable, not an intentional clear
                vals.pop("value")
            else:
                vals["value"] = plain
    e = {"t": t, "g": r["gid"] or ensure_gid(conn, t, r["_rid"]), "ts": ts, "n": node, "v": vals}
    if initial:
        e["i"] = 1
    return e


def _meta(conn, t, gid, cols, ts, node):
    conn.executemany("INSERT INTO sync_meta(tbl, gid, col, ts, node) VALUES (?,?,?,?,?) "
                     "ON CONFLICT(tbl, gid, col) DO UPDATE SET ts = excluded.ts, node = excluded.node",
                     [(t, gid, c, ts, node) for c in cols])


def initial_entries(conn, node, skip_new_commands=False):
    """Все строки синхронизируемых таблиц — при первом включении синхронизации на компьютере (метка времени 0:
    любое последующее изменение важнее; среди начальных значений непустое важнее пустого).

    ``skip_new_commands`` нужен только транспорту с отдельным endpoint команд; файловый v1 по-прежнему
    выгружает полный initial dump.
    """
    _require_legacy_export(conn)
    out = []
    shared = set(SHARED_SETTINGS)
    for t in TABLES:
        cols = [c for c in _cols(conn, t) if c not in ("gid", *SURROGATE)]
        if not cols:
            continue
        for r in conn.execute(f"SELECT rowid AS _rid, * FROM {t}").fetchall():
            if t == "settings" and r["key"] not in shared:
                continue
            if skip_new_commands and t == "remote_commands" and r["status"] == "new":
                continue
            e = _entry(conn, t, r, cols, 0, node, initial=True)
            _meta(conn, t, e["g"], list(e["v"]), 0, node)
            out.append(e)
    return out


def _collect_entries(conn, node, skip_new_commands=False, dump_flag="dumped"):
    """Собрать записи из initial dump/sync_outbox внутри уже открытой транзакции записи.

    Функция не пишет файлы и не шифрует объекты: это позволяет каналу сначала сохранить точный ciphertext
    в собственной постоянной очереди. Удаление sync_outbox и служебные meta происходят в той же транзакции,
    которую фиксирует вызывающий код. ``dump_flag`` разделяет первичную выгрузку независимых каналов;
    по умолчанию поведение и состав записей файлового v1 не меняются.
    """
    _require_legacy_export(conn)
    entries = []
    if _flag(conn, dump_flag) is None:
        entries += initial_entries(conn, node, skip_new_commands=skip_new_commands)
        _set_flag(conn, dump_flag, 1)
    rows = conn.execute("SELECT * FROM sync_outbox ORDER BY id").fetchall()
    grouped = {}
    for o in rows:
        k = (o["tbl"], o["rid"])
        g = grouped.setdefault(k, {"cols": set(), "del": None})
        if o["col"] == "-":
            g["del"] = o["gid"]
            g["cols"] = set()
        else:
            g["cols"].add(o["col"])
            g["del"] = None
    for (t, rid), g in grouped.items():
        if t not in TABLES:
            continue
        ts = _clock(conn)
        if g["del"] is not None or (not g["cols"] and _row(conn, t, rid) is None):
            gid = g["del"]
            if gid:
                entries.append({"t": t, "g": gid, "ts": ts, "n": node, "d": 1})
                _meta(conn, t, gid, ["-"], ts, node)
            continue
        r = _row(conn, t, rid)
        if r is None:
            continue
        if skip_new_commands and t == "remote_commands" and r["status"] == "new":
            continue
        allc = [c for c in _cols(conn, t) if c not in ("gid", *SURROGATE)]
        cols = allc if "*" in g["cols"] else [c for c in allc if c in g["cols"]]
        if not cols:
            continue
        e = _entry(conn, t, r, cols, ts, node)
        _meta(conn, t, e["g"], list(e["v"]), ts, node)
        entries.append(e)
    if rows:
        conn.execute("DELETE FROM sync_outbox WHERE id <= ?", (rows[-1]["id"],))
    return entries


def export(db, key, rootp=None):
    """Перенести очередь изменений в журнал компьютера. Возвращает число записей."""
    conn = db.conn
    _require_legacy_export(conn)
    rootp = rootp or root(db)
    node = node_id(db)
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        entries = _collect_entries(conn, node)
        if entries:
            with _journal(rootp, node).open("a", encoding="ascii", newline="\n") as f:
                for e in entries:
                    f.write(seal(key, e) + "\n")
                f.flush()
                os.fsync(f.fileno())
        conn.commit()
        return len(entries)
    except Exception:
        conn.rollback()
        raise


# ---------------------------------------------------------------- применение чужих изменений
def _newer(ts, node, val, cur):
    """Новое значение важнее текущего? cur — (ts, node, значение) или None."""
    if cur is None:
        return True
    cts, cnode, cval = cur
    if ts != cts:
        return ts > cts
    if ts == 0:                                    # начальные выгрузки: непустое важнее пустого
        if _empty(cval) != _empty(val):
            return _empty(cval)
        if val == cval:
            return False
        return node < cnode
    return node > cnode


def apply_entry(conn, e):
    """Применить запись журнала. Возвращает True, если что-то изменилось; Unresolved — нет связанной записи."""
    t, gid, ts, node = e["t"], e["g"], int(e["ts"]), e["n"]
    if t not in TABLES or not _cols(conn, t):
        return False
    _observe(conn, ts)
    local = conn.execute(f"SELECT rowid AS _rid, * FROM {t} WHERE gid = ?", (gid,)).fetchone()
    tomb = conn.execute("SELECT ts, node FROM sync_meta WHERE tbl = ? AND gid = ? AND col = '-'", (t, gid)).fetchone()
    if t == "settings" and local is not None and local["key"] not in SHARED_SETTINGS:
        return False                               # личная настройка компьютера не изменяется и не удаляется извне
    if e.get("d"):
        if tomb and (tomb[0], tomb[1]) >= (ts, node):
            return False
        latest = conn.execute("SELECT MAX(ts) FROM sync_meta WHERE tbl = ? AND gid = ? AND col != '-'", (t, gid)).fetchone()[0]
        _meta(conn, t, gid, ["-"], ts, node)
        if local is not None and (latest is None or ts >= latest):
            conn.execute(f"DELETE FROM {t} WHERE rowid = ?", (local["_rid"],))
            return True
        return False
    if t == "settings":
        # принимаются только общие настройки — и при добавлении, и при изменении (запись об изменении может не
        # содержать ключа: тогда он берётся из своей строки с тем же gid). Иначе запись журнала могла бы изменить
        # личную настройку компьютера (путь к браузеру, папку копий и т. п.)
        key = e["v"].get("key", local["key"] if local is not None else None)
        if key not in SHARED_SETTINGS or (local is not None and local["key"] != key):
            return False
    if tomb and tomb[0] >= ts:
        return False                               # удалено позже этого изменения
    cols = set(_cols(conn, t))
    newer = sorted(c for c in e["v"] if c not in cols and c not in SURROGATE and c != "gid")
    if newer:
        raise NewerColumns(f"{t}:{gid}: столбцы {', '.join(newer)}")
    vals = {}
    for c, v in e["v"].items():
        if c not in cols or c in SURROGATE or c == "gid":
            continue
        vals[c] = _in_value(conn, t, c, v)          # может бросить Unresolved — запись откладывается
    if t == "settings" and "value" in vals:
        from . import secretstore as SS
        skey = vals.get("key") or (local["key"] if local is not None else None)
        if SS.is_secret(skey or ""):
            if local is not None and SS.unprotect(local["value"]) == vals["value"]:
                vals["value"] = local["value"]           # то же значение — без лишней перезаписи
            else:
                vals["value"] = SS.protect(vals["value"])
    if local is None:
        nat = TABLES[t]["nat"]
        if nat and all(c in vals for c in nat):     # строка с тем же естественным ключом уже есть — та же запись
            where = " AND ".join(f"{c} IS ?" for c in nat)
            same = conn.execute(f"SELECT rowid AS _rid, * FROM {t} WHERE {where}", [vals[c] for c in nat]).fetchone()
            if same is not None:
                if same["gid"] and same["gid"] != gid:
                    conn.execute("UPDATE sync_meta SET gid = ? WHERE tbl = ? AND gid = ?", (gid, t, same["gid"]))
                conn.execute(f"UPDATE {t} SET gid = ? WHERE rowid = ?", (gid, same["_rid"]))
                local = conn.execute(f"SELECT rowid AS _rid, * FROM {t} WHERE rowid = ?", (same["_rid"],)).fetchone()
    if local is None:
        if TABLES[t]["nat"] and not all(c in vals for c in TABLES[t]["nat"]):
            raise Unresolved(f"{t}:{gid} (нет ключа записи)")
        if not _has_required(conn, t, vals):
            raise Unresolved(f"{t}:{gid} (нет полной записи)")
        names = list(vals) + ["gid"]
        try:
            conn.execute(f"INSERT INTO {t}({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                         [*vals.values(), gid])
        except sqlite3.IntegrityError as ex:
            raise Unresolved(f"{t}:{gid}: {ex}")
        _meta(conn, t, gid, list(vals), ts, node)
        return True
    meta = {r[0]: (r[1], r[2]) for r in conn.execute("SELECT col, ts, node FROM sync_meta WHERE tbl = ? AND gid = ?", (t, gid))}
    upd = {}
    for c, v in vals.items():
        cur = (meta[c][0], meta[c][1], local[c]) if c in meta else None
        if local[c] == v:
            if cur is None or _newer(ts, node, v, cur):
                _meta(conn, t, gid, [c], ts, node)
            continue
        if _newer(ts, node, v, cur):
            if cur is not None and cur[0] and ts - cur[0] < 120_000 and cur[1] != node and not _empty(local[c]) \
                    and t in ("cases", "hearing_plan", "deadlines", "case_groups"):
                conn.execute("INSERT INTO sync_conflicts(tbl, gid, col, lost, won, node, at) VALUES (?,?,?,?,?,?,datetime('now','localtime'))",
                             (t, gid, c, str(local[c]), str(v), node))
            upd[c] = v
            _meta(conn, t, gid, [c], ts, node)
    if upd:
        conn.execute(f"UPDATE {t} SET {', '.join(c + ' = ?' for c in upd)} WHERE rowid = ?", [*upd.values(), local["_rid"]])
        return True
    return False


def _has_required(conn, t, vals):
    for r in conn.execute(f"PRAGMA table_info({t})"):
        name, notnull, default, pk = r[1], r[3], r[4], r[5]
        if notnull and default is None and not pk and name not in vals:
            return False
    return True


def _iter_lines(path: Path, offset: int, block=None):
    """Полные строки файла с позиции offset: (строка без перевода строки, позиция сразу после неё).
    Неполная последняя строка (файл ещё дописывается или синхронизируется) не выдаётся и не считается прочитанной.
    Файл открывается только на время чтения одного блока - не мешает OneDrive его обновлять."""
    block = block or READ_BLOCK
    pos = base = offset
    buf = b""
    ident = None
    while True:
        with path.open("rb") as f:
            # файл заменили между блоками (восстановление OneDrive, копия из облака): чтение прекращается на
            # последней целой строке прежнего файла, остаток читается в следующий раз с проверкой размера
            # (import_peers) - а не с середины нового файла (рецензия волн 1-2, F6)
            st = os.fstat(f.fileno())
            cur = (st.st_dev, st.st_ino)
            if ident is None:
                ident = cur
            elif cur != ident or st.st_size < pos:
                return
            f.seek(pos)
            data = f.read(block)
        if not data:
            return
        pos += len(data)
        buf += data
        start = 0
        while True:
            nl = buf.find(b"\n", start)
            if nl < 0:
                break
            yield buf[start:nl], base + nl + 1
            start = nl + 1
        buf = buf[start:]
        base += start


def _peer_entries(path: Path, offset: int, key, peer):
    """Записи журнала компьютера с позиции offset: (запись, узел, позиция после строки, длина строки).
    Пустые строки пропускаются; на строке, которую нельзя расшифровать (ещё не синхронизирована целиком или
    чужой ключ), чтение журнала останавливается - она будет прочитана в следующий раз."""
    try:
        for raw, end in _iter_lines(path, offset):
            line = raw.decode("ascii", "ignore").strip()
            if not line:
                continue
            try:
                e = unseal(key, line)
            except Exception:  # noqa - остановиться на этой строке (смещение останется перед ней)
                return
            yield e, peer, end, len(raw) + 1
    except OSError:
        return                                     # журнал недоступен - уже применённое сохранено, остальное позже


def _order(item):
    e = item[0]
    return int(e.get("ts", 0)), e.get("n", "")


def _apply_portion(conn, entries, offsets):
    """Применить порцию записей и сохранить смещения журналов одной транзакцией. Записи без связанной записи
    откладываются в sync_pending той же транзакцией. Возвращает (применено, {таблица: число}).

    Порция сортируется по (время, узел): heapq.merge сохраняет общий порядок только для журналов, упорядоченных
    по времени, а журнал телефона после перезапуска при переводе часов назад (или журнал, восстановленный из
    копии) может быть не упорядочен. В пределах порции порядок применения - ровно прежний (полная сортировка)."""
    entries = sorted(entries, key=lambda e: _order((e,)))
    applied, stats = 0, {}
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        _set_flag(conn, "applying", 1)
        todo = entries
        for _rnd in range(3):
            nxt = []
            for e in todo:
                try:
                    if apply_entry(conn, e):
                        applied += 1
                        stats[e["t"]] = stats.get(e["t"], 0) + 1
                except Unresolved:
                    nxt.append(e)
            todo = nxt
            if not todo:
                break
        now = time.time()
        conn.executemany("INSERT INTO sync_pending(entry, added, first) VALUES (?, ?, ?)",
                         [(json.dumps(e, ensure_ascii=False), now, now) for e in todo])
        newer = sum(1 for e in todo if _is_newer(conn, e))
        if newer:
            _set_flag(conn, "newer_pending", int(_flag(conn, "newer_pending", 0) or 0) + newer)
        for peer, off in offsets.items():
            conn.execute("INSERT INTO sync_peers(node, offset, seen) VALUES (?, ?, datetime('now','localtime')) "
                         "ON CONFLICT(node) DO UPDATE SET offset = excluded.offset, seen = excluded.seen", (peer, off))
        _set_flag(conn, "applying", None)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return applied, stats


def _prepare(conn):
    """gid строк, у которых его ещё нет (например, суды, добавленные обновлением справочника)."""
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        _set_flag(conn, "applying", 1)
        for t in TABLES:
            if _cols(conn, t):
                for (rid,) in conn.execute(f"SELECT rowid FROM {t} WHERE gid IS NULL"
                                           + (f" AND key IN ({', '.join('?' * len(SHARED_SETTINGS))})" if t == "settings" else ""),
                                           SHARED_SETTINGS if t == "settings" else ()).fetchall():
                    ensure_gid(conn, t, rid)
        _set_flag(conn, "applying", None)
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _is_newer(conn, e):
    """Запись отложена из-за столбцов более новой версии (а не из-за отсутствия связанной записи)."""
    if e.get("d") or e.get("t") not in TABLES:
        return False
    cols = set(_cols(conn, e["t"]))
    return any(c not in cols and c not in SURROGATE and c != "gid" for c in (e.get("v") or {}))


def _retry_pending(conn):
    """Повторить отложенные записи (до трёх проходов, порциями по id). Применённые удаляются из sync_pending в той же
    транзакции; неприменённые остаются (по сроку не удаляются). Возвращает (применено, {таблица: число})."""
    applied, stats = 0, {}
    for _rnd in range(3):
        progress, last = False, 0
        while True:
            rows = conn.execute("SELECT id, entry FROM sync_pending WHERE id > ? ORDER BY id LIMIT ?",
                                (last, CHUNK_LINES)).fetchall()
            if not rows:
                break
            last = rows[-1][0]
            done, part, keep = [], {}, []
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            try:
                _set_flag(conn, "applying", 1)
                for rid, raw in rows:
                    e = json.loads(raw)
                    try:
                        if apply_entry(conn, e):
                            part[e["t"]] = part.get(e["t"], 0) + 1
                        done.append(rid)
                    except Unresolved:
                        keep.append(rid)
                conn.executemany("DELETE FROM sync_pending WHERE id = ?", [(r,) for r in done])
                now = time.time()                  # как в прежних версиях: added - время последней попытки
                conn.executemany("UPDATE sync_pending SET added = ?, first = COALESCE(first, added) WHERE id = ?",
                                 [(now, r) for r in keep])
                _set_flag(conn, "applying", None)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            if done:
                progress = True
            for t, n in part.items():
                stats[t] = stats.get(t, 0) + n
                applied += n
        if not progress:
            break
    try:                                           # сколько записей ждут обновления этой версии программы
        newer = sum(1 for (raw,) in conn.execute("SELECT entry FROM sync_pending") if _is_newer(conn, json.loads(raw)))
        if newer != int(_flag(conn, "newer_pending", 0) or 0):
            conn.commit()
            _set_flag(conn, "newer_pending", newer or None)
            conn.commit()
    except (sqlite3.Error, ValueError, KeyError):
        pass
    return applied, stats


def _pending_old(conn, now=None):
    """(число, время самой давней) отложенных записей, ожидающих дольше PENDING_DAYS."""
    lim = (now or time.time()) - PENDING_DAYS * 86400
    since = "COALESCE(first, added)" if "first" in _cols(conn, "sync_pending") else "added"
    n, oldest = conn.execute(f"SELECT COUNT(*), MIN({since}) FROM sync_pending WHERE {since} < ?", (lim,)).fetchone()
    return n, oldest


def pending_notice(conn, now=None):
    """Текст предупреждения о давно отложенных записях для сводки и окна настроек или "" (нет таких записей).

    Контракт для владельцев сводки (bot.summary_text) и окна настроек (ui_settings.py): тот же текст отдаётся в
    status(db)["pending_notice"] и в результате run_once/import_peers (ключ "pending_notice", только если не
    пустой); вывести его как есть, без собственного подсчёта. Записи не удаляются, предупреждение - только
    сведения для пользователя."""
    now = now or time.time()
    newer = int(_flag(conn, "newer_pending", 0) or 0)
    head = (f"Синхронизация: {newer} записей с других компьютеров сделаны более новой версией программы и ждут "
            "обновления этого компьютера (сохранены, будут применены после обновления). " if newer else "")
    n, oldest = _pending_old(conn, now)
    if not n:
        return head.strip()
    days = int((now - oldest) // 86400) if oldest else PENDING_DAYS
    return head + (f"Синхронизация: {n} записей с других компьютеров ожидают связанных записей дольше {PENDING_DAYS} дней "
            f"(самая давняя - {days} дн.). Записи сохранены и будут применены, когда придут связанные записи; "
            f"проверьте, что все компьютеры подключены к общей папке.")


def _warn_pending(conn, n, oldest):
    """Предупреждение в журнал программы о давно отложенных записях (не чаще раза в сутки)."""
    now = time.time()
    if now - float(_flag(conn, "pending_warned", 0) or 0) < WARN_EVERY:
        return
    _set_flag(conn, "pending_warned", now)
    conn.commit()
    text = pending_notice(conn, now)
    if text:
        from . import bot as botmod
        botmod.log(text)


def import_peers(db, key, rootp=None):
    """Применить новые записи из журналов других компьютеров. Возвращает {'applied': n, 'tables': {...},
    'pending': отложено, 'pending_old': из них ожидают дольше PENDING_DAYS, 'pending_notice': текст для сводки
    (только если pending_old не 0)}.

    Журналы читаются порциями (CHUNK_LINES строк или CHUNK_BYTES байт); записи всех журналов идут в порядке
    (время, узел), как прежде. Записи порции и новые смещения журналов фиксируются одной транзакцией: после сбоя
    повторный запуск применяет незафиксированную порцию заново - без пропусков и без повторов."""
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise SyncError("Устаревшая синхронизация недоступна в коммерческой версии.")
    conn = db.conn
    rootp = rootp or root(db)
    me = node_id(db)
    jdir = rootp / "journal"
    if not jdir.exists():
        return {"applied": 0, "tables": {}}
    _migrate_pending(conn)
    streams = []
    for f in sorted(jdir.glob("*.jsonl")):
        peer = f.stem
        if peer == me:
            continue
        row = conn.execute("SELECT offset FROM sync_peers WHERE node = ?", (peer,)).fetchone()
        off = row[0] if row else 0
        try:
            if f.stat().st_size < off:
                off = 0                                # файл заменён (например, восстановлен) - читаем заново
        except OSError:
            continue
        streams.append(_peer_entries(f, off, key, peer))
    stats = {}
    applied = 0

    def add(res):
        nonlocal applied
        applied += res[0]
        for t, n in res[1].items():
            stats[t] = stats.get(t, 0) + n

    _prepare(conn)
    portion, offsets, size = [], {}, 0
    for e, peer, end, ln in heapq.merge(*streams, key=_order):
        portion.append(e)
        offsets[peer] = end
        size += ln
        if len(portion) >= CHUNK_LINES or size >= CHUNK_BYTES:
            add(_apply_portion(conn, portion, offsets))
            portion, offsets, size = [], {}, 0
    if portion:
        add(_apply_portion(conn, portion, offsets))
    add(_retry_pending(conn))
    pending = conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0]
    n_old, oldest = _pending_old(conn)
    out = {"applied": applied, "tables": stats, "pending": pending, "pending_old": n_old}
    if n_old:
        _warn_pending(conn, n_old, oldest)
    if n_old or _flag(conn, "newer_pending"):
        out["pending_notice"] = pending_notice(conn)
    return out


# ---------------------------------------------------------------- отметки компьютеров, бот, плановые задачи
def heartbeat(db, rootp=None, bot_able=False, bot_since=None, started=None, version=""):
    rootp = rootp or root(db)
    d = rootp / "nodes"
    d.mkdir(parents=True, exist_ok=True)
    data = {"node": node_id(db), "name": node_name(db), "ts": time.time(), "bot": bool(bot_able),
            "bot_since": bot_since, "started": started or time.time(), "version": version}
    from . import license as LIC
    from . import role as ROLE
    if LIC.enabled(db):
        data.update(ROLE.heartbeat_info(db, nodes(rootp)))
    tmp = d / f"{data['node']}.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / f"{data['node']}.json")
    return data


def leave(db, rootp=None):
    """Корректное завершение: отметка компьютера снимается, бот сразу переходит к другому компьютеру."""
    try:
        (rootp or root(db)).joinpath("nodes", f"{node_id(db)}.json").unlink()
    except OSError:
        pass


def nodes(rootp: Path, now=None):
    now = now or time.time()
    out = []
    for f in (rootp / "nodes").glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        d["alive"] = now - float(d.get("ts", 0)) < ALIVE
        out.append(d)
    return sorted(out, key=lambda d: d.get("name") or "")


def bot_decision(me, others_and_me, now=None):
    """Кто ведёт Telegram-бота. Возвращает (узел ведущего или None, может ли этот компьютер стать ведущим сейчас).
    Действительная назначенная роль из heartbeat заменяет выборы; ROLE_WAIT означает ожидание живого кандидата.
    Без назначенной роли ведущий — включённый компьютер, раньше всех взявший бота; если такого нет, бота берёт
    компьютер, запущенный раньше остальных (после паузы GRACE, чтобы увидеть отметки других компьютеров)."""
    now = now or time.time()
    mine_role = next((n for n in others_and_me if n.get("node") == me and n.get("role_nonce")), None)
    if mine_role is not None:
        primary = mine_role.get("role_primary")
        backup = mine_role.get("role_backup")
        if primary and isinstance(backup, list):
            # Пересчёт по свежему набору heartbeat: восстановившийся primary сразу отменяет резерв, не дожидаясь
            # следующего heartbeat резерва (иначе на интервале между отметками оба могли бы вести бота).
            alive_ids = {n.get("install_id") for n in others_and_me if n.get("alive") and n.get("install_id")}
            selected = next((iid for iid in [primary] + backup if iid in alive_ids), None)
        else:
            selected = mine_role.get("role_host")  # совместимость с ранней отметкой формата К3
        hosts = [n for n in others_and_me
                 if selected and n.get("alive") and n.get("install_id") == selected]
        if not hosts:
            return ROLE_WAIT, False
        # Повтор install_id возможен после копирования базы: выбираем один sync-узел детерминированно.
        return min(hosts, key=lambda n: n["node"])["node"], False
    alive = [n for n in others_and_me if n.get("alive")]
    hosts = [n for n in alive if n.get("bot_since")]
    if hosts:
        h = min(hosts, key=lambda n: (float(n["bot_since"]), n["node"]))
        return h["node"], False
    able = [n for n in alive if n.get("bot")]
    mine = next((n for n in alive if n["node"] == me), None)
    if not able or mine is None or not mine.get("bot"):
        return None, False
    first = min(able, key=lambda n: (float(n.get("started", now)), n["node"]))
    return None, first["node"] == me and now - float(mine.get("started", now)) >= GRACE


def claim(db, slot, rootp=None, now=None):
    """Заявка на однократную задачу: 'wait' — ждать; 'won' — выполнять; 'lost' — выполняет другой узел.
    Действительный документ роли заменяет соревнование заявок назначением администратора."""
    rootp = rootp or root(db)
    now = now or time.time()
    from . import license as LIC
    from . import role as ROLE
    if LIC.enabled(db):
        verdict = ROLE.decision(db, LIC.install_id(db), now=now)
        if verdict != "auto":
            return verdict
    d = rootp / "slots"
    d.mkdir(parents=True, exist_ok=True)
    me = node_id(db)
    mine = d / f"{slot}.{me}.json"
    if not mine.exists():
        mine.write_text(json.dumps({"ts": now, "node": me}), encoding="utf-8")
        return "wait"
    try:
        my_ts = float(json.loads(mine.read_text(encoding="utf-8"))["ts"])
    except (OSError, ValueError, KeyError):
        my_ts = now
    if now - my_ts < SETTLE:
        return "wait"
    claims = []
    for f in d.glob(f"{slot}.*.json"):
        try:
            c = json.loads(f.read_text(encoding="utf-8"))
            claims.append((float(c["ts"]), c["node"]))
        except (OSError, ValueError, KeyError):
            continue
    return "won" if min(claims) == (my_ts, me) else "lost"


def cleanup_slots(rootp: Path, days=3):
    lim = time.time() - days * 86400
    for f in (rootp / "slots").glob("*.json"):
        try:
            if f.stat().st_mtime < lim:
                f.unlink()
        except OSError:
            pass


# ---------------------------------------------------------------- включение и цикл
def enable_local(db, passphrase, name=""):
    """Включить зашифрованную совместную работу без OneDrive для ручного Wi-Fi.

    Общая папка и первичный файловый dump здесь не нужны: снимок создаёт
    ``wifi_snapshot``, а записи телефона принимает локальный HTTPS. Переключение
    на PC↔PC каналы позже использует тот же ``sync_node`` и ключ фирмы.
    """
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise SyncError("Совместная работа на нескольких ПК недоступна в коммерческой версии.")
    key = derive_key(passphrase)
    if name:
        db.set_setting("sync_name", name.strip())
    db.set_setting("sync_key", base64.b64encode(key).decode("ascii"))
    db.set_setting("sync_channel", "wifi")
    install(db.conn)
    _set_flag(db.conn, "on", 1)
    node_id(db)
    db.conn.commit()
    return {"exported": 0, "applied": 0}


def enable(db, folder, passphrase, name=""):
    """Включить синхронизацию на этом компьютере (проверка фразы, служебные таблицы, первая выгрузка)."""
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise SyncError("Совместная работа на нескольких ПК недоступна в коммерческой версии.")
    key = derive_key(passphrase)
    db.set_setting("sync_dir", str(folder))
    if name:
        db.set_setting("sync_name", name.strip())
    rootp = root(db)
    rootp.mkdir(parents=True, exist_ok=True)
    check_key(rootp, key)
    db.set_setting("sync_key", base64.b64encode(key).decode("ascii"))   # производный ключ, не сама фраза
    install(db.conn)
    _set_flag(db.conn, "on", 1)
    db.conn.commit()
    node_id(db)
    n = export(db, key, rootp)
    r = import_peers(db, key, rootp)
    return {"exported": n, **r}


def disable(db):
    _set_flag(db.conn, "on", None)
    db.conn.execute("DELETE FROM sync_outbox")
    db.conn.commit()
    try:
        leave(db)
    except SyncError:
        pass


def key_of(db):
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise SyncError("Устаревший общий ключ недоступен в коммерческой версии.")
    k = db.get_setting("sync_key", "")
    if not k:
        raise SyncError("Не задана парольная фраза синхронизации.")
    return base64.b64decode(k)


def run_once(db, pull_gist=True):
    """Цикл синхронизации: выгрузить свои изменения, применить чужие (pull_gist — правки телефона через интернет)."""
    from . import license as LIC
    if LIC.COMMERCIAL_BUILD:
        raise SyncError("Устаревшая синхронизация недоступна в коммерческой версии.")
    _require_legacy_export(db.conn)
    key = key_of(db)
    rootp = root(db)
    if not rootp.exists():
        raise SyncError(f"Общая папка недоступна: {rootp}")
    n = export(db, key, rootp)
    try:                                       # правки телефона, пришедшие через интернет (gist)
        from . import mobile_gist
        if pull_gist and mobile_gist.enabled(db):
            mobile_gist.pull_journals(db, rootp)
    except Exception as ex:  # noqa
        db.set_setting("mobile_gist_error", str(ex)[:300])
    r = import_peers(db, key, rootp)
    now = time.time()
    if n or r.get("applied") or now - _last_write[0] >= 300 or not db.get_setting("sync_last", ""):
        db.set_setting("sync_last", time.strftime("%Y-%m-%d %H:%M:%S"))   # без обмена — не чаще раза в 5 минут
        _last_write[0] = now
    return {"exported": n, **r}


_last_write = [0.0]


def status(db):
    out = {"enabled": enabled(db), "node": node_id(db), "name": node_name(db), "last": db.get_setting("sync_last", ""),
           "outbox": db.conn.execute("SELECT COUNT(*) FROM sync_outbox").fetchone()[0],
           "pending": db.conn.execute("SELECT COUNT(*) FROM sync_pending").fetchone()[0],
           "pending_old": _pending_old(db.conn)[0], "pending_notice": pending_notice(db.conn),
           "conflicts": db.conn.execute("SELECT COUNT(*) FROM sync_conflicts").fetchone()[0], "nodes": []}
    try:
        out["nodes"] = nodes(root(db))
    except SyncError:
        pass
    return out
