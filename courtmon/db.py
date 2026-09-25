"""Локальная база данных SQLite."""
import sqlite3
from datetime import datetime
from pathlib import Path

from .courts_seed import KNOWN_URLS, seed

SCHEMA = """
CREATE TABLE IF NOT EXISTS courts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    region TEXT,
    platform TEXT,
    url TEXT,
    enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS cases (
    id INTEGER PRIMARY KEY,
    category TEXT NOT NULL,
    court_id INTEGER REFERENCES courts(id),
    number TEXT,
    uid TEXT,
    url TEXT,
    client TEXT,
    status TEXT,
    instance TEXT,
    state TEXT,
    parties TEXT,
    next_hearing TEXT,
    notes TEXT,
    monitored INTEGER NOT NULL DEFAULT 1,
    last_checked TEXT,
    created_at TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    event_date TEXT,
    event_time TEXT,
    name TEXT,
    result TEXT,
    fingerprint TEXT,
    detected_at TEXT,
    UNIQUE(case_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS changes (
    id INTEGER PRIMARY KEY,
    case_id INTEGER REFERENCES cases(id) ON DELETE CASCADE,
    detected_at TEXT,
    description TEXT,
    notified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS acts (
    id INTEGER PRIMARY KEY,
    case_id INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    name TEXT,
    url TEXT,
    saved_path TEXT,
    detected_at TEXT,
    UNIQUE(case_id, url)
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""

CASE_FIELDS = [
    "category", "court_id", "number", "uid", "url", "client", "status",
    "instance", "state", "parties", "next_hearing", "notes", "monitored",
]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class Database:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        if self.conn.execute("SELECT COUNT(*) FROM courts").fetchone()[0] == 0:
            self.conn.executemany(
                "INSERT INTO courts(name, region, platform, url) VALUES (?,?,?,?)", seed()
            )
        # уточнённые адреса сайтов (проверены на образцах страниц)
        for name, url in KNOWN_URLS.items():
            self.conn.execute("UPDATE courts SET url = ? WHERE name = ? AND COALESCE(url, '') = ''", (url, name))
        self.conn.commit()

    # --- суды ---
    def courts(self, only_enabled=False):
        q = "SELECT * FROM courts"
        if only_enabled:
            q += " WHERE enabled = 1"
        q += " ORDER BY CASE region WHEN 'г. Москва' THEN 1 WHEN 'Московская область' THEN 2 ELSE 3 END, name"
        return self.conn.execute(q).fetchall()

    def add_court(self, name, region, platform, url):
        self.conn.execute(
            "INSERT INTO courts(name, region, platform, url, enabled) VALUES (?,?,?,?,1)",
            (name, region, platform, url),
        )
        self.conn.commit()

    def update_court(self, court_id, **fields):
        allowed = {"name", "region", "platform", "url", "enabled"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if not sets:
            return
        self.conn.execute(
            f"UPDATE courts SET {', '.join(k + ' = ?' for k in sets)} WHERE id = ?",
            (*sets.values(), court_id),
        )
        self.conn.commit()

    def delete_court(self, court_id):
        used = self.conn.execute("SELECT COUNT(*) FROM cases WHERE court_id = ?", (court_id,)).fetchone()[0]
        if used:
            raise ValueError("К этому суду привязаны дела; его можно отключить, но не удалить.")
        self.conn.execute("DELETE FROM courts WHERE id = ?", (court_id,))
        self.conn.commit()

    # --- дела ---
    def cases(self):
        return self.conn.execute(
            """SELECT cases.*, courts.name AS court_name FROM cases
               LEFT JOIN courts ON courts.id = cases.court_id
               ORDER BY COALESCE(cases.next_hearing, '9999'), cases.id"""
        ).fetchall()

    def case(self, case_id):
        return self.conn.execute(
            """SELECT cases.*, courts.name AS court_name FROM cases
               LEFT JOIN courts ON courts.id = cases.court_id WHERE cases.id = ?""",
            (case_id,),
        ).fetchone()

    def save_case(self, data: dict, case_id=None) -> int:
        data = {k: data.get(k) for k in CASE_FIELDS}
        if case_id is None:
            cols = list(data) + ["created_at", "updated_at"]
            vals = list(data.values()) + [now(), now()]
            cur = self.conn.execute(
                f"INSERT INTO cases({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals
            )
            case_id = cur.lastrowid
        else:
            self.conn.execute(
                f"UPDATE cases SET {', '.join(k + ' = ?' for k in data)}, updated_at = ? WHERE id = ?",
                (*data.values(), now(), case_id),
            )
        self.conn.commit()
        return case_id

    def court(self, court_id):
        return self.conn.execute("SELECT * FROM courts WHERE id = ?", (court_id,)).fetchone()

    def court_by_host(self, host):
        for c in self.courts():
            if c["url"] and host and host.lower() in c["url"].lower():
                return c
        return None

    def update_case_fields(self, case_id, **fields):
        if not fields:
            return
        self.conn.execute(
            f"UPDATE cases SET {', '.join(k + ' = ?' for k in fields)} WHERE id = ?",
            (*fields.values(), case_id),
        )
        self.conn.commit()

    def add_event(self, case_id, ev) -> bool:
        cur = self.conn.execute(
            """INSERT OR IGNORE INTO events(case_id, event_date, event_time, name, result, fingerprint, detected_at)
               VALUES (?,?,?,?,?,?,?)""",
            (case_id, ev.date, ev.time, ev.name,
             "; ".join(x for x in (ev.place, ev.result, ev.basis, ev.note) if x), ev.fingerprint(), now()),
        )
        return cur.rowcount > 0

    def events_count(self, case_id):
        return self.conn.execute("SELECT COUNT(*) FROM events WHERE case_id = ?", (case_id,)).fetchone()[0]

    def act_known(self, case_id, url):
        return self.conn.execute("SELECT 1 FROM acts WHERE case_id = ? AND url = ?", (case_id, url)).fetchone() is not None

    def add_act(self, case_id, name, url, saved_path):
        self.conn.execute(
            "INSERT OR IGNORE INTO acts(case_id, name, url, saved_path, detected_at) VALUES (?,?,?,?,?)",
            (case_id, name, url, saved_path, now()),
        )
        self.conn.commit()

    def commit(self):
        self.conn.commit()

    def delete_case(self, case_id):
        self.conn.execute("DELETE FROM cases WHERE id = ?", (case_id,))
        self.conn.commit()

    # --- журнал изменений ---
    def changes(self, limit=500):
        return self.conn.execute(
            """SELECT changes.*, cases.number, cases.client, courts.name AS court_name
               FROM changes LEFT JOIN cases ON cases.id = changes.case_id
               LEFT JOIN courts ON courts.id = cases.court_id
               ORDER BY changes.detected_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()

    def add_change(self, case_id, description):
        self.conn.execute(
            "INSERT INTO changes(case_id, detected_at, description) VALUES (?,?,?)",
            (case_id, now(), description),
        )
        self.conn.commit()

    def events(self, case_id):
        return self.conn.execute(
            "SELECT * FROM events WHERE case_id = ? ORDER BY event_date, event_time, id", (case_id,)
        ).fetchall()

    # --- настройки ---
    def get_setting(self, key, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key, value):
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.conn.commit()
