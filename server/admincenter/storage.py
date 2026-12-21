"""Хранилище админ-центра (SQLite): фирмы-клиенты, ключи активации, установки, оплаты, журналы диагностики.

Одна фирма - одна подписка: оплаченный период (paid_until), тариф (разрешённые блоки функций и число рабочих
мест), статус. Ключ активации привязан к фирме. Установка (копия программы на конкретном компьютере) привязана
к фирме и считается рабочим местом - их число ограничено тарифом.
"""
import json
import secrets
import sqlite3
import string
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS firms (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    tariff     TEXT NOT NULL DEFAULT '{}',   -- JSON: {"blocks": [...], "seats": N, "period_days": 30, "price": "1990.00"}
    paid_until TEXT,                          -- конец оплаченного периода (ISO, UTC)
    status     TEXT NOT NULL DEFAULT 'active',-- active / blocked
    lock_mode  TEXT NOT NULL DEFAULT 'hard',  -- режим блокировки при неоплате: hard (полная) / soft (мягкая)
    pay_token  TEXT,                          -- случайный токен публичной ссылки оплаты
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS activation_keys (
    key        TEXT PRIMARY KEY,              -- ключ активации (>= 50 символов разного регистра)
    firm_id    INTEGER NOT NULL REFERENCES firms(id),
    status     TEXT NOT NULL DEFAULT 'active',-- active / revoked
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS installations (
    install_id   TEXT PRIMARY KEY,            -- идентификатор установки (с компьютера клиента)
    firm_id      INTEGER NOT NULL REFERENCES firms(id),
    key          TEXT,                         -- по какому ключу активирована
    machine_info TEXT,                         -- технические сведения (ОС, имя узла) - без персональных данных
    activated_at TEXT,
    last_seen    TEXT
);
CREATE TABLE IF NOT EXISTS payments (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id      INTEGER REFERENCES firms(id),
    provider     TEXT,
    ext_id       TEXT,                          -- идентификатор платежа у платёжного сервиса (для идемпотентности)
    amount       TEXT,
    period_days  INTEGER,
    received_at  TEXT,
    new_paid_until TEXT,
    UNIQUE(provider, ext_id)
);
CREATE TABLE IF NOT EXISTS diag_logs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id     INTEGER,
    install_id  TEXT,
    received_at TEXT,
    app_version TEXT,
    kind        TEXT,
    message     TEXT                            -- только технические сведения (без паролей и персональных данных)
);
"""


def _utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _iso(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


LOCK_MODES = ("soft", "hard")


def _new_pay_token(conn):
    """Сгенерировать уникальный токен ссылки оплаты (192 бита случайности)."""
    while True:
        token = secrets.token_urlsafe(24)
        if not conn.execute("SELECT 1 FROM firms WHERE pay_token = ?", (token,)).fetchone():
            return token


def connect(path):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    # миграция существующих баз: колонка режима блокировки (для старых фирм - «soft», их поведение не меняется)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(firms)")}
    if "lock_mode" not in cols:
        conn.execute("ALTER TABLE firms ADD COLUMN lock_mode TEXT NOT NULL DEFAULT 'soft'")
    if "pay_token" not in cols:
        conn.execute("ALTER TABLE firms ADD COLUMN pay_token TEXT")
    # Старые фирмы получают ссылку при открытии базы; уже выданные токены не меняются.
    for row in conn.execute("SELECT id FROM firms WHERE pay_token IS NULL OR pay_token = ''").fetchall():
        conn.execute("UPDATE firms SET pay_token = ? WHERE id = ?", (_new_pay_token(conn), row[0]))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_firms_pay_token ON firms(pay_token)")
    conn.commit()
    return conn


# ----------------------------------------------------------------- ключи активации
_KEY_ALPHABET = string.ascii_letters + string.digits


def generate_key(length: int = 60) -> str:
    """Ключ активации: не менее 50 символов разного регистра. Гарантируем буквы обоих регистров и цифру."""
    length = max(50, length)
    while True:
        key = "".join(secrets.choice(_KEY_ALPHABET) for _ in range(length))
        if any(c.islower() for c in key) and any(c.isupper() for c in key) and any(c.isdigit() for c in key):
            return key


def valid_key_format(key: str) -> bool:
    k = (key or "").strip()
    return len(k) >= 50 and any(c.islower() for c in k) and any(c.isupper() for c in k)


class Storage:
    def __init__(self, path):
        self.path = Path(path)
        self.conn = connect(self.path)

    # ---- фирмы ----
    def create_firm(self, name, blocks=None, seats=1, days=30, lock_mode="hard", period_days=30, price=None):
        if lock_mode not in LOCK_MODES:
            raise ValueError(f"Режим блокировки должен быть одним из {LOCK_MODES}")
        tariff_data = {"blocks": blocks or [], "seats": int(seats), "period_days": int(period_days)}
        if price is not None:
            tariff_data["price"] = str(price)
        tariff = json.dumps(tariff_data, ensure_ascii=False)
        paid_until = _iso(_utcnow() + timedelta(days=int(days)))
        cur = self.conn.execute(
            "INSERT INTO firms(name, tariff, paid_until, status, lock_mode, pay_token, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (name, tariff, paid_until, "active", lock_mode, _new_pay_token(self.conn), _iso(_utcnow())))
        self.conn.commit()
        return cur.lastrowid

    def firm(self, firm_id):
        row = self.conn.execute("SELECT * FROM firms WHERE id = ?", (firm_id,)).fetchone()
        return dict(row) if row else None

    def firms(self):
        return [dict(r) for r in self.conn.execute("SELECT * FROM firms ORDER BY id").fetchall()]

    def ensure_pay_token(self, firm_id):
        """Вернуть токен ссылки оплаты, создав его для старой записи при необходимости."""
        row = self.conn.execute("SELECT pay_token FROM firms WHERE id = ?", (firm_id,)).fetchone()
        if not row:
            return None
        if row[0]:
            return row[0]
        token = _new_pay_token(self.conn)
        self.conn.execute(
            "UPDATE firms SET pay_token = ? WHERE id = ? AND (pay_token IS NULL OR pay_token = '')",
            (token, firm_id))
        self.conn.commit()
        return self.conn.execute("SELECT pay_token FROM firms WHERE id = ?", (firm_id,)).fetchone()[0]

    def firm_by_pay_token(self, token):
        if not token:
            return None
        row = self.conn.execute("SELECT * FROM firms WHERE pay_token = ?", (token,)).fetchone()
        return dict(row) if row else None

    def set_status(self, firm_id, status):
        self.conn.execute("UPDATE firms SET status = ? WHERE id = ?", (status, firm_id))
        self.conn.commit()

    def set_lock_mode(self, firm_id, lock_mode):
        """Режим блокировки при неоплате: hard - полная (коммерческие клиенты), soft - только фоновые функции."""
        if lock_mode not in LOCK_MODES:
            raise ValueError(f"Режим блокировки должен быть одним из {LOCK_MODES}")
        self.conn.execute("UPDATE firms SET lock_mode = ? WHERE id = ?", (lock_mode, firm_id))
        self.conn.commit()

    def extend(self, firm_id, days):
        """Продлить оплаченный период на days дней (от большей из дат: сегодня или текущий конец периода)."""
        f = self.firm(firm_id)
        if not f:
            return None
        base = _utcnow()
        cur = self._parse(f["paid_until"])
        if cur and cur > base:
            base = cur
        new = _iso(base + timedelta(days=int(days)))
        self.conn.execute("UPDATE firms SET paid_until = ?, status = 'active' WHERE id = ?", (new, firm_id))
        self.conn.commit()
        return new

    # ---- ключи ----
    def issue_key(self, firm_id, length=60):
        key = generate_key(length)
        self.conn.execute("INSERT INTO activation_keys(key, firm_id, status, created_at) VALUES (?,?,?,?)",
                          (key, firm_id, "active", _iso(_utcnow())))
        self.conn.commit()
        return key

    def key_firm(self, key):
        row = self.conn.execute("SELECT * FROM activation_keys WHERE key = ? AND status = 'active'", (key,)).fetchone()
        return dict(row) if row else None

    def revoke_key(self, key):
        self.conn.execute("UPDATE activation_keys SET status = 'revoked' WHERE key = ?", (key,))
        self.conn.commit()

    # ---- установки ----
    def installations(self, firm_id):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM installations WHERE firm_id = ? ORDER BY activated_at", (firm_id,)).fetchall()]

    def seats_used(self, firm_id):
        return self.conn.execute("SELECT COUNT(*) FROM installations WHERE firm_id = ?", (firm_id,)).fetchone()[0]

    def bind_installation(self, install_id, firm_id, key, machine_info=""):
        exists = self.conn.execute("SELECT 1 FROM installations WHERE install_id = ?", (install_id,)).fetchone()
        now = _iso(_utcnow())
        if exists:
            self.conn.execute("UPDATE installations SET firm_id=?, key=?, machine_info=?, last_seen=? WHERE install_id=?",
                              (firm_id, key, machine_info, now, install_id))
        else:
            self.conn.execute(
                "INSERT INTO installations(install_id, firm_id, key, machine_info, activated_at, last_seen) "
                "VALUES (?,?,?,?,?,?)", (install_id, firm_id, key, machine_info, now, now))
        self.conn.commit()

    def installation(self, install_id):
        row = self.conn.execute("SELECT * FROM installations WHERE install_id = ?", (install_id,)).fetchone()
        return dict(row) if row else None

    def touch_installation(self, install_id):
        self.conn.execute("UPDATE installations SET last_seen = ? WHERE install_id = ?", (_iso(_utcnow()), install_id))
        self.conn.commit()

    # ---- оплаты ----
    def record_payment(self, firm_id, provider, ext_id, amount, period_days):
        """Записать оплату и продлить подписку. Идемпотентно по (provider, ext_id). Возвращает новый конец периода."""
        dup = self.conn.execute("SELECT new_paid_until FROM payments WHERE provider = ? AND ext_id = ?",
                                (provider, ext_id)).fetchone()
        if dup:
            return dup[0]           # этот платёж уже учтён
        new_until = self.extend(firm_id, period_days)
        self.conn.execute(
            "INSERT INTO payments(firm_id, provider, ext_id, amount, period_days, received_at, new_paid_until) "
            "VALUES (?,?,?,?,?,?,?)", (firm_id, provider, ext_id, str(amount), int(period_days),
                                       _iso(_utcnow()), new_until))
        self.conn.commit()
        return new_until

    # ---- журналы диагностики ----
    def add_diag(self, firm_id, install_id, app_version, kind, message):
        self.conn.execute(
            "INSERT INTO diag_logs(firm_id, install_id, received_at, app_version, kind, message) VALUES (?,?,?,?,?,?)",
            (firm_id, install_id, _iso(_utcnow()), app_version, kind, message))
        self.conn.commit()

    def diag_logs(self, firm_id=None, limit=200):
        if firm_id:
            rows = self.conn.execute("SELECT * FROM diag_logs WHERE firm_id = ? ORDER BY id DESC LIMIT ?",
                                     (firm_id, limit)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM diag_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def _parse(s):
        try:
            return datetime.strptime((s or "")[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
