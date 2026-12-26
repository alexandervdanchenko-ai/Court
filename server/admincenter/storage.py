"""Хранилище админ-центра (SQLite): фирмы-клиенты, ключи активации, установки, оплаты, журналы диагностики.

Одна фирма - одна подписка: оплаченный период (paid_until), тариф (разрешённые блоки функций и число рабочих
мест), статус. Ключ активации привязан к фирме. Установка (копия программы на конкретном компьютере) привязана
к фирме и считается рабочим местом - их число ограничено тарифом.
"""
import json
import hashlib
import os
import threading
import secrets
import sqlite3
import string
from decimal import Decimal, InvalidOperation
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
    auto_renew INTEGER NOT NULL DEFAULT 0,    -- автопродление только по явному согласию
    saved_payment_method_id TEXT,             -- payment_method.id, сохранённый ЮKassa
    saved_payment_method_type TEXT,           -- подтверждённый тип метода, NULL для прежних привязок
    renew_fail_count INTEGER NOT NULL DEFAULT 0,
    last_renew_error TEXT,
    last_renew_attempt TEXT,
    auto_renew_disabled_at TEXT,              -- отказ именно пользователя на странице оплаты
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
CREATE TABLE IF NOT EXISTS node_roles (
    firm_id      INTEGER PRIMARY KEY REFERENCES firms(id),
    primary_install_id TEXT NOT NULL,          -- назначенный администратором ведущий install_id
    backup       TEXT NOT NULL DEFAULT '[]',   -- упорядоченный JSON-массив резервных install_id
    worker_install_id TEXT,                    -- единственный server-worker; исполняет только команды phone-primary
    updated_at   TEXT NOT NULL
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
CREATE TABLE IF NOT EXISTS payment_orders (
    order_id TEXT PRIMARY KEY,
    firm_id INTEGER NOT NULL REFERENCES firms(id),
    provider TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    amount TEXT NOT NULL,
    currency TEXT NOT NULL,
    period_days INTEGER NOT NULL,
    mode TEXT NOT NULL,
    save_method INTEGER NOT NULL DEFAULT 0,
    method_fingerprint TEXT NOT NULL DEFAULT '',
    provider_payment_id TEXT,
    credited_until TEXT,
    provider_status TEXT,
    refunded_amount TEXT NOT NULL DEFAULT '0.00',
    observed_at TEXT,
    reconcile_attempt_at TEXT,
    created_at TEXT NOT NULL,
    UNIQUE(provider, provider_payment_id)
);
CREATE INDEX IF NOT EXISTS idx_orders_firm_mode_created ON payment_orders(firm_id,mode,created_at);
CREATE TABLE IF NOT EXISTS payment_review_holds (
    order_id TEXT PRIMARY KEY REFERENCES payment_orders(order_id),
    firm_id INTEGER NOT NULL REFERENCES firms(id),
    refunded_amount TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    resolved_at TEXT,
    resolution_note TEXT
);
CREATE INDEX IF NOT EXISTS idx_payment_review_firm ON payment_review_holds(firm_id,resolved_at);
CREATE TABLE IF NOT EXISTS personal_renew_consents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    firm_id INTEGER NOT NULL REFERENCES firms(id),
    amount TEXT NOT NULL,
    period_days INTEGER NOT NULL,
    method_fingerprint TEXT NOT NULL,
    agreed_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_personal_active_renew_consent
    ON personal_renew_consents(firm_id) WHERE revoked_at IS NULL;
CREATE TABLE IF NOT EXISTS renew_payments (
    firm_id      INTEGER NOT NULL REFERENCES firms(id),
    period_end   TEXT NOT NULL,                 -- paid_until, для которого создан автоплатёж
    payment_id   TEXT,
    idempotence_key TEXT NOT NULL UNIQUE,
    status       TEXT NOT NULL,                 -- creating / pending / succeeded / failed
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    PRIMARY KEY(firm_id, period_end)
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


def _open_connection(path, existing_identity=None):
    if existing_identity is None:
        conn = sqlite3.connect(str(path), timeout=30)
    else:
        # SQLite mode=rw is mandatory on every production connection: a DB
        # lost between startup or requests must never be silently recreated.
        def verify():
            try:
                m = path.lstat()
                if (path.resolve(strict=True) != path or
                        (m.st_dev, m.st_ino, m.st_nlink) != existing_identity):
                    raise ValueError()
            except (OSError, ValueError):
                raise RuntimeError("PRODUCTION_DATABASE_CHANGED") from None
        verify()
        conn = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=30)
        try:
            verify()
        except BaseException:
            conn.close()
            raise
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def connect(path, existing_identity=None):
    from .provider_order_provenance import enabled as provider_journal_enabled
    from .versioned_checkout_consent import enabled as checkout_consent_enabled
    if existing_identity is not None and (provider_journal_enabled() or checkout_consent_enabled()):
        raise RuntimeError("Synthetic provider journal cannot use production database")
    conn = _open_connection(path, existing_identity)
    conn.executescript(SCHEMA)
    # Serialize read/check/ALTER across startup workers.
    conn.execute("BEGIN IMMEDIATE")
    # Миграции существующих баз идемпотентны и не меняют уже назначенные primary/backup.
    role_cols = {r[1] for r in conn.execute("PRAGMA table_info(node_roles)")}
    if "worker_install_id" not in role_cols:
        conn.execute("ALTER TABLE node_roles ADD COLUMN worker_install_id TEXT")
    # миграция существующих баз: колонка режима блокировки (для старых фирм - «soft», их поведение не меняется)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(firms)")}
    if "lock_mode" not in cols:
        conn.execute("ALTER TABLE firms ADD COLUMN lock_mode TEXT NOT NULL DEFAULT 'soft'")
    if "pay_token" not in cols:
        conn.execute("ALTER TABLE firms ADD COLUMN pay_token TEXT")
    for name, definition in (
            ("auto_renew", "INTEGER NOT NULL DEFAULT 0"),
            ("saved_payment_method_id", "TEXT"),
            ("saved_payment_method_type", "TEXT"),
            ("renew_fail_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_renew_error", "TEXT"),
            ("last_renew_attempt", "TEXT"),
            ("auto_renew_disabled_at", "TEXT")):
        if name not in cols:
            conn.execute(f"ALTER TABLE firms ADD COLUMN {name} {definition}")
    order_cols = {r[1] for r in conn.execute("PRAGMA table_info(payment_orders)")}
    for name, definition in (("provider_status", "TEXT"), ("refunded_amount", "TEXT NOT NULL DEFAULT '0.00'"),
                             ("observed_at", "TEXT"), ("reconcile_attempt_at", "TEXT")):
        if name not in order_cols:
            conn.execute(f"ALTER TABLE payment_orders ADD COLUMN {name} {definition}")
    # Старые фирмы получают ссылку при открытии базы; уже выданные токены не меняются.
    for row in conn.execute("SELECT id FROM firms WHERE pay_token IS NULL OR pay_token = ''").fetchall():
        conn.execute("UPDATE firms SET pay_token = ? WHERE id = ?", (_new_pay_token(conn), row[0]))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_firms_pay_token ON firms(pay_token)")
    from .versioned_tariff import install_schema
    try:
        install_schema(conn)
        from .provider_order_provenance import install_schema as install_provider_journal
        install_provider_journal(conn)
        from .versioned_checkout_consent import install_schema as install_checkout_consent
        install_checkout_consent(conn)
    except BaseException:
        conn.rollback()
        conn.close()
        raise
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


class CheckoutRateLimit(ValueError):
    """Too many new personal checkout orders."""


class CheckoutPending(ValueError):
    """An unresolved personal browser payment already exists."""


class ManualRenewalOnly(ValueError):
    """Commercial individual accounts may only renew manually by SBP."""


class Storage:
    def __init__(self, path, *, existing_identity=None):
        self.path = Path(path).absolute() if str(path) != ":memory:" else Path(path)
        self._existing_identity = existing_identity
        self._local = threading.local()
        self._local.conn = connect(self.path, existing_identity)
        self._local.pid = os.getpid()
        self._memory_owner = threading.get_ident() if str(path) == ":memory:" else None

    @property
    def conn(self):
        # SQLite connections are thread-bound and cannot be shared across
        # forked WSGI workers. Schema setup happens once, not on request.
        old = getattr(self._local, "conn", None)
        if old is not None and getattr(self._local, "pid", None) == os.getpid():
            return old
        if self._memory_owner is not None:
            raise RuntimeError("In-memory database is confined to its creating thread/process.")
        if old is not None:
            old.close()
        self._local.conn = _open_connection(self.path, self._existing_identity)
        self._local.pid = os.getpid()
        return self._local.conn

    def close_current(self, *, discard_memory=False):
        """Close only the current thread's connection; roll back abandoned writes.

        Request teardown retains a same-thread in-memory database; failed app
        construction explicitly discards it because there is no usable app.
        """
        if self._memory_owner is not None and not discard_memory:
            return  # same-thread in-memory tests retain their database
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            finally:
                self._local.conn = None
                self._local.pid = None

    # ---- фирмы ----
    def _create_firm_locked(self, name, blocks=None, seats=1, days=30, lock_mode="hard", period_days=30, price=None, now=None):
        if lock_mode not in LOCK_MODES:
            raise ValueError(f"Режим блокировки должен быть одним из {LOCK_MODES}")
        tariff_data = {"blocks": blocks or [], "seats": int(seats), "period_days": int(period_days)}
        if price is not None:
            tariff_data["price"] = str(price)
        tariff = json.dumps(tariff_data, ensure_ascii=False)
        moment = now or _utcnow()
        paid_until = _iso(moment + timedelta(days=int(days)))
        cur = self.conn.execute(
            "INSERT INTO firms(name, tariff, paid_until, status, lock_mode, pay_token, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (name, tariff, paid_until, "active", lock_mode, _new_pay_token(self.conn), _iso(moment)))
        return cur.lastrowid


    def create_firm(self, name, blocks=None, seats=1, days=30, lock_mode="hard", period_days=30, price=None):
        firm_id = self._create_firm_locked(name, blocks=blocks, seats=seats, days=days, lock_mode=lock_mode,
                                           period_days=period_days, price=price)
        self.conn.commit()
        return firm_id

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
        return dict(row) if row and not self.is_personal_firm(row["id"]) else None

    def set_status(self, firm_id, status):
        self.conn.execute("UPDATE firms SET status = ? WHERE id = ?", (status, firm_id))
        self.conn.commit()

    def set_lock_mode(self, firm_id, lock_mode):
        """Режим блокировки при неоплате: hard - полная (коммерческие клиенты), soft - только фоновые функции."""
        if lock_mode not in LOCK_MODES:
            raise ValueError(f"Режим блокировки должен быть одним из {LOCK_MODES}")
        self.conn.execute("UPDATE firms SET lock_mode = ? WHERE id = ?", (lock_mode, firm_id))
        self.conn.commit()

    def _revoke_personal_consent_locked(self, firm_id, now):
        self.conn.execute("UPDATE personal_renew_consents SET revoked_at=? WHERE firm_id=? AND revoked_at IS NULL",
                          (_iso(now), firm_id))

    @staticmethod
    def valid_payment_method_id(value):
        return isinstance(value, str) and 0 < len(value) <= 256 and bool(value.strip())

    @staticmethod
    def _renew_terms(firm):
        tariff = json.loads(firm["tariff"])
        amount = Decimal(str(tariff.get("price")))
        period = int(tariff.get("period_days", 30))
        if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")) or period <= 0:
            raise ValueError("Некорректный тариф.")
        method = firm.get("saved_payment_method_id")
        fingerprint = hashlib.sha256(method.encode("utf-8")).hexdigest() if Storage.valid_payment_method_id(method) else ""
        return f"{amount:.2f}", period, fingerprint

    def personal_renew_authorized(self, firm, amount, period, fingerprint):
        """Commercial individual buyers never authorize automatic charges.

        Retain the callable contract for older internal consumers; a saved
        method and historical consent are evidence, not current authority.
        """
        return False

    def legacy_personal_renew_consent(self, firm):
        """Read-only marker for a prior consent that may still be revoked."""
        return bool(firm.get("auto_renew") or self.conn.execute(
            "SELECT 1 FROM personal_renew_consents WHERE firm_id=? AND revoked_at IS NULL",
            (firm["id"],)).fetchone())

    def set_personal_auto_renew(self, firm_id, enabled, amount=None, period=None, paid_until=None, now=None,
                                *, authorize=None):
        """Revoke commercial individual consent; new automatic consent is forbidden.

        Existing HTTP owner reauthorization still runs under the same write
        lock before reading or mutating consent. Old rows are retained.
        """
        moment = now or _utcnow()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            if authorize is not None and not authorize():
                raise PermissionError("Personal account session no longer authorized.")
            firm = self.firm(firm_id)
            if not firm or not self.is_personal_firm(firm_id):
                raise ValueError("Личный аккаунт не найден.")
            if enabled:
                raise ManualRenewalOnly("Продление возможно только вручную через СБП.")
            self._revoke_personal_consent_locked(firm_id, moment)
            self.conn.execute("UPDATE firms SET auto_renew=0,auto_renew_disabled_at=? WHERE id=?",
                              (_iso(moment),firm_id))
            self.conn.commit()
        except BaseException:
            self.conn.rollback()
            raise

    def set_auto_renew(self, firm_id, enabled, by_user=False, now=None):
        """Legacy administration cannot opt a personal account into recurring charges."""
        if self.is_personal_firm(firm_id):
            if enabled:
                raise ManualRenewalOnly("Продление возможно только вручную через СБП.")
            return self.set_personal_auto_renew(firm_id, False, now=now)
        disabled_at = _iso(now or _utcnow()) if by_user and not enabled else None
        if enabled:
            self.conn.execute(
                "UPDATE firms SET auto_renew = 1, renew_fail_count = 0, last_renew_error = NULL, "
                "last_renew_attempt = NULL, auto_renew_disabled_at = NULL WHERE id = ?", (firm_id,))
        else:
            self.conn.execute(
                "UPDATE firms SET auto_renew = 0, auto_renew_disabled_at = ? WHERE id = ?",
                (disabled_at, firm_id))
        self.conn.commit()

    def payment_succeeded(self, firm_id, payment_method_id=None):
        """Зафиксировать успешную оплату и, если ЮKassa её вернула, сохранённую привязку способа."""
        if self.is_personal_firm(firm_id) and payment_method_id:
            raise ManualRenewalOnly("Сохранение способа для автосписания недоступно.")
        self.conn.execute(
            "UPDATE firms SET saved_payment_method_id = COALESCE(?, saved_payment_method_id), "
            "renew_fail_count = 0, last_renew_error = NULL WHERE id = ?",
            (payment_method_id or None, firm_id))
        self.conn.commit()

    def record_renew_failure(self, firm_id, error, now=None):
        """Увеличить счётчик неудач (максимум 5) и вернуть новое значение."""
        row = self.conn.execute("SELECT renew_fail_count FROM firms WHERE id = ?", (firm_id,)).fetchone()
        if not row:
            return None
        count = min(5, int(row[0] or 0) + 1)
        self.conn.execute(
            "UPDATE firms SET renew_fail_count = ?, last_renew_error = ?, last_renew_attempt = ? WHERE id = ?",
            (count, str(error or "Неизвестная ошибка автоплатежа")[:1000], _iso(now or _utcnow()), firm_id))
        self.conn.commit()
        return count

    def renew_payment(self, firm_id, period_end):
        row = self.conn.execute(
            "SELECT * FROM renew_payments WHERE firm_id = ? AND period_end = ?",
            (firm_id, period_end)).fetchone()
        return dict(row) if row else None

    def renew_admission_valid(self, firm_id, period_end, amount, period_days, fingerprint, now, order_id=None):
        # Even a pre-policy reservation or consent must not dispatch another
        # commercial individual charge. Legacy nonpersonal firms are separate.
        if self.is_personal_firm(firm_id):
            return False
        firm = self.firm(firm_id)
        if (not firm or firm["status"] != "active" or not firm["auto_renew"]
                or firm["paid_until"] != period_end or self.payment_review_pending(firm_id)):
            return False
        try:
            if self._renew_terms(firm) != (amount,period_days,fingerprint) or not fingerprint:
                return False
        except (ValueError, TypeError, InvalidOperation):
            return False
        return True

    def begin_renew_payment(self, firm_id, period_end, idempotence_key, now=None, terms=None):
        """Reserve an attempt under current authorization and paid deadline, across workers."""
        now = now or _utcnow()
        moment = _iso(now)
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            if terms is None or not self.renew_admission_valid(firm_id, period_end, *terms, now, idempotence_key):
                self.conn.commit()
                return False
            existing = self.renew_payment(firm_id, period_end)
            if existing:
                if existing["status"] != "failed":
                    self.conn.commit()
                    return False
                cur = self.conn.execute(
                    "UPDATE renew_payments SET payment_id = NULL, idempotence_key = ?, status = 'creating', "
                    "updated_at = ? WHERE firm_id = ? AND period_end = ? AND status = 'failed'",
                    (idempotence_key, moment, firm_id, period_end))
            else:
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO renew_payments"
                    "(firm_id, period_end, payment_id, idempotence_key, status, created_at, updated_at) "
                    "VALUES (?,?,NULL,?,'creating',?,?)",
                    (firm_id, period_end, idempotence_key, moment, moment))
            if cur.rowcount == 1:
                self.conn.execute("UPDATE firms SET last_renew_attempt = ? WHERE id = ?", (moment, firm_id))
            self.conn.commit()
            return cur.rowcount == 1
        except BaseException:
            self.conn.rollback()
            raise

    def finish_renew_payment(self, firm_id, period_end, status, payment_id=None, now=None):
        self.conn.execute(
            "UPDATE renew_payments SET status = ?, payment_id = ?, updated_at = ? "
            "WHERE firm_id = ? AND period_end = ? AND (status != 'succeeded' OR ? = 'succeeded')",
            (status, payment_id or None, _iso(now or _utcnow()), firm_id, period_end, status))
        self.conn.commit()

    def mark_renew_payment_succeeded(self, payment_id, now=None):
        if payment_id:
            self.conn.execute(
                "UPDATE renew_payments SET status = 'succeeded', updated_at = ? WHERE payment_id = ?",
                (_iso(now or _utcnow()), payment_id))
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
    def is_personal_firm(self, firm_id):
        # Старые standalone базы admin_tool до миграции personal_accounts.
        if not self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='personal_accounts'").fetchone():
            return False
        return self.conn.execute("SELECT 1 FROM personal_accounts WHERE firm_id=?", (firm_id,)).fetchone() is not None

    def _trial_end(self, firm_id):
        """Registration timestamp + exactly seven elapsed UTC days."""
        try:
            row = self.conn.execute(
                "SELECT created_at,trial_until FROM personal_accounts WHERE firm_id=?",
                (firm_id,)).fetchone()
            if row is None:
                return None
            start, end = row
            if (type(start) is not int or type(end) is not int or start < 0
                    or end != start + 7 * 86400):
                return None
            return datetime.fromtimestamp(end, timezone.utc).replace(tzinfo=None)
        except (sqlite3.Error, ValueError, OverflowError, OSError):
            return None

    def _has_paid_ledger(self, firm_id):
        return self.conn.execute(
            "SELECT 1 FROM payments WHERE firm_id=? LIMIT 1", (firm_id,)).fetchone() is not None

    def personal_entitlement(self, firm_id, now):
        """Separate historic trial from actual access; now is trusted UTC."""
        firm = self.firm(firm_id)
        trial = self._trial_end(firm_id)
        paid = self._has_paid_ledger(firm_id)
        end = self._parse(firm["paid_until"]) if firm else None
        from .owner_complimentary import grant_state
        complimentary = grant_state(self.conn, firm_id)
        if complimentary == "active" or (complimentary == "revoked" and not paid):
            valid_registration = trial is not None and now >= trial - timedelta(days=7)
            active = (complimentary == "active" and valid_registration and firm
                      and firm["status"] == "active" and not self.payment_review_pending(firm_id))
            return {"trial_status": "unavailable", "subscription_kind": "complimentary" if active else "inactive",
                    "trial_until": trial, "effective_until": None, "active": bool(active),
                    "trial_payment_allowed": False}
        if paid:
            trial_status = "replaced"
        elif trial is None or now < trial - timedelta(days=7):
            trial_status = "unavailable"
            end = None
        else:
            trial_status = "active" if now < trial else "expired"
            end = min(end, trial) if end else None
        kind = "unavailable" if trial_status == "unavailable" else "inactive"
        if (firm and firm["status"] == "active" and end and end > now
                and not self.payment_review_pending(firm_id)):
            kind = "paid" if paid else "trial"
        return {"trial_status": trial_status, "subscription_kind": kind,
                "trial_until": trial, "effective_until": end,
                "active": kind in ("trial", "paid"),
                "trial_payment_allowed": trial_status != "unavailable"}

    def require_trial_payment_available(self, firm_id, now):
        if not self.personal_entitlement(firm_id, now)["trial_payment_allowed"]:
            raise ValueError("Регистрационный срок бесплатного периода не подтверждён.")

    def issue_key(self, firm_id, length=60):
        if self.is_personal_firm(firm_id):
            raise ValueError("Личная подписка использует вход по электронной почте, не ключ активации.")
        key = generate_key(length)
        self.conn.execute("INSERT INTO activation_keys(key, firm_id, status, created_at) VALUES (?,?,?,?)",
                          (key, firm_id, "active", _iso(_utcnow())))
        self.conn.commit()
        return key

    def key_firm(self, key):
        row = self.conn.execute("SELECT * FROM activation_keys WHERE key = ? AND status = 'active'", (key,)).fetchone()
        return dict(row) if row and not self.is_personal_firm(row["firm_id"]) else None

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

    def activate_installation(self, install_id, key, machine_info=""):
        """Проверить ключ, владельца устройства и число мест единой транзакцией.

        Параллельные WSGI-воркеры не могут оба занять последнее место.
        Существующую установку нельзя перепривязать к другому владельцу
        через публичную активацию; смена владельца требует отдельной процедуры.
        """
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            kinfo = self.key_firm(key)
            firm = self.firm(kinfo["firm_id"]) if kinfo else None
            if not firm or firm["status"] != "active" or self.is_personal_firm(firm["id"]):
                raise ValueError("Ключ или подписка не активны.")
            inst = self.installation(install_id)
            if inst and inst["firm_id"] != firm["id"]:
                raise ValueError("Установка недоступна для активации.")
            try:
                tariff = json.loads(firm["tariff"] or "{}")
                seats = int(tariff.get("seats", 1))
                if seats <= 0:
                    raise ValueError
            except (AttributeError, TypeError, ValueError, OverflowError):
                raise ValueError("Некорректное число рабочих мест.") from None
            if not inst and self.seats_used(firm["id"]) >= seats:
                raise ValueError("Исчерпано число рабочих мест по тарифу.")
            now = _iso(_utcnow())
            if inst:
                self.conn.execute(
                    "UPDATE installations SET key=?, machine_info=?, last_seen=? WHERE install_id=?",
                    (key, machine_info, now, install_id))
            else:
                self.conn.execute(
                    "INSERT INTO installations(install_id, firm_id, key, machine_info, activated_at, last_seen) "
                    "VALUES (?,?,?,?,?,?)", (install_id, firm["id"], key, machine_info, now, now))
            self.conn.commit()
            return firm
        except BaseException:
            self.conn.rollback()
            raise

    def installation(self, install_id):
        row = self.conn.execute("SELECT * FROM installations WHERE install_id = ?", (install_id,)).fetchone()
        return dict(row) if row else None

    def touch_installation(self, install_id):
        self.conn.execute("UPDATE installations SET last_seen = ? WHERE install_id = ?", (_iso(_utcnow()), install_id))
        self.conn.commit()

    # ---- назначенные роли узлов (К3) ----
    def set_primary(self, firm_id, install_id, backup=None, worker=None):
        """Назначить primary, резерв и единственного worker. Все узлы должны принадлежать этой фирме.

        Повторный вызов без ``worker`` намеренно снимает старое назначение, чтобы оно не осталось незаметным.
        """
        if not self.firm(firm_id):
            raise ValueError(f"Фирма id={firm_id} не найдена")
        primary = (install_id or "").strip()
        backup = list(backup or [])
        worker = (worker or "").strip() or None
        if not primary:
            raise ValueError("Не указан ведущий узел")
        if any(not isinstance(x, str) or not x.strip() for x in backup):
            raise ValueError("Некорректный идентификатор резервного узла")
        backup = [x.strip() for x in backup]
        if primary in backup or len(set(backup)) != len(backup):
            raise ValueError("Узел не должен повторяться в списке резерва")
        if worker and (worker == primary or worker in backup):
            raise ValueError("Server-worker не должен совпадать с ведущим или резервным узлом")
        known = {x["install_id"] for x in self.installations(firm_id)}
        candidates = [primary] + backup + ([worker] if worker else [])
        unknown = [x for x in candidates if x not in known]
        if unknown:
            raise ValueError("Узлы не принадлежат фирме или не активированы: " + ", ".join(unknown))
        self.conn.execute(
            "INSERT INTO node_roles(firm_id, primary_install_id, backup, worker_install_id, updated_at) "
            "VALUES (?,?,?,?,?) ON CONFLICT(firm_id) DO UPDATE SET primary_install_id=excluded.primary_install_id, "
            "backup=excluded.backup, worker_install_id=excluded.worker_install_id, updated_at=excluded.updated_at",
            (firm_id, primary, json.dumps(backup, ensure_ascii=False), worker, _iso(_utcnow())))
        self.conn.commit()

    def clear_primary(self, firm_id):
        """Снять назначение ведущего узла и всего резерва. Повторный вызов безопасен."""
        if not self.firm(firm_id):
            raise ValueError(f"Фирма id={firm_id} не найдена")
        cur = self.conn.execute("DELETE FROM node_roles WHERE firm_id = ?", (firm_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def get_roles(self, firm_id):
        """Роли фирмы или None. Ключ worker добавлен только при фактическом назначении."""
        row = self.conn.execute("SELECT * FROM node_roles WHERE firm_id = ?", (firm_id,)).fetchone()
        if not row:
            return None
        try:
            backup = json.loads(row["backup"] or "[]")
        except (TypeError, ValueError):
            backup = []
        out = {"firm_id": row["firm_id"], "primary": row["primary_install_id"],
               "backup": backup if isinstance(backup, list) else []}
        if row["worker_install_id"]:
            out["worker"] = row["worker_install_id"]
        return out

    # ---- оплаты ----
    def _record_payment_locked(self, firm_id, provider, ext_id, amount, period_days):
        if str(provider or "").strip().lower() == "tochka":
            raise ValueError("Для Точки необходим подтверждённый локальный заказ.")
        dup = self.conn.execute("SELECT firm_id, new_paid_until FROM payments WHERE provider = ? AND ext_id = ?",
                                (provider, ext_id)).fetchone()
        if dup:
            if dup["firm_id"] != firm_id:
                raise ValueError("Платёж уже учтён для другой подписки.")
            return dup["new_paid_until"]
        firm = self.firm(firm_id)
        if not firm:
            raise ValueError("Подписка не найдена.")
        moment = _utcnow()
        current_end = self._parse(firm["paid_until"])
        if self.is_personal_firm(firm_id) and not self._has_paid_ledger(firm_id):
            trial = self._trial_end(firm_id)
            if trial is None or moment < trial - timedelta(days=7):
                raise ValueError("Регистрационный срок бесплатного периода не подтверждён.")
            # First verified payment replaces trial. Duplicate returned above.
            current_end = moment
        new_until = _iso(max(moment, current_end or moment) + timedelta(days=period_days))
        self.conn.execute("UPDATE firms SET paid_until = ? WHERE id = ?", (new_until, firm_id))
        self.conn.execute(
            "INSERT INTO payments(firm_id, provider, ext_id, amount, period_days, received_at, new_paid_until) "
            "VALUES (?,?,?,?,?,?,?)", (firm_id, provider, ext_id, str(amount), period_days,
                                        _iso(moment), new_until))
        return new_until

    def record_payment(self, firm_id, provider, ext_id, amount, period_days):
        """Legacy-учёт оплаты одной транзакцией. Для ЮKassa используется заказ."""
        provider, ext_id = str(provider or "").strip(), str(ext_id or "").strip()
        if provider.lower() == "tochka":
            raise ValueError("Для Точки необходим подтверждённый локальный заказ.")
        if not provider or not ext_id:
            raise ValueError("Не указан платёжный провайдер или идентификатор платежа.")
        period_days = int(period_days)
        if period_days <= 0:
            raise ValueError("Некорректный период продления.")
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            new_until = self._record_payment_locked(firm_id, provider, ext_id, amount, period_days)
            self.conn.commit()
            return new_until
        except BaseException:
            self.conn.rollback()
            raise

    def payment_order(self, order_id):
        row = self.conn.execute("SELECT * FROM payment_orders WHERE order_id=?", (order_id,)).fetchone()
        return dict(row) if row else None

    def create_payment_order(self, order_id, firm_id, shop_id, amount, period_days,
                             mode="manual", save_method=False, method_fingerprint="", now=None,
                             personal_limit=False, browser_single_pending=False, *, tariff_selection=None, consent_binding=None, authorize=None):
        """Сохранить неизменяемые условия до запроса к платёжной системе."""
        try:
            price = Decimal(str(amount))
            if not price.is_finite() or price <= 0 or price != price.quantize(Decimal("0.01")):
                raise ValueError("Некорректная цена.")
        except (InvalidOperation, TypeError):
            raise ValueError("Некорректная цена.") from None
        if not order_id or not shop_id or int(period_days) <= 0 or mode not in ("manual", "renew"):
            raise ValueError("Некорректные данные заказа.")
        fields = (firm_id, "yookassa", str(shop_id), f"{price:.2f}", "RUB",
                  int(period_days), mode, int(bool(save_method)), str(method_fingerprint))
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            # Browser/API checkout binds the admitted session to the same
            # transaction that can reserve an immutable order. A revoked
            # session must not leave an unbound order blocking new checkout.
            if authorize is not None and (not callable(authorize) or authorize() is not True):
                raise PermissionError("Требуется вход.")
            moment = now or _utcnow()
            from .versioned_tariff import verify_existing_selection, bind_new_selection
            previous = self.payment_order(order_id)
            if not previous and (personal_limit or self.is_personal_firm(firm_id)):
                self.require_trial_payment_available(firm_id, moment)
            if self.is_personal_firm(firm_id) and (mode != "manual" or bool(save_method) or str(method_fingerprint) != ""):
                # Reject creation/re-dispatch of a historical automatic or
                # saved-method order; its status/refund/history remain readable.
                raise ManualRenewalOnly("Продление возможно только вручную через СБП без сохранения способа.")
            from .versioned_checkout_consent import enabled as consent_enabled, _ConsentBinding
            if consent_binding is not None:
                if type(consent_binding) is not _ConsentBinding or tariff_selection is not None or not consent_enabled() or not personal_limit or not browser_single_pending:
                    raise ValueError("Invalid synthetic checkout acknowledgement")
                tariff_selection=consent_binding.prepare(self,order_id,fields,moment,previous)
            elif consent_enabled() and tariff_selection is not None:
                raise ValueError("Server-issued acknowledgement required for this fixture stage")
            from .provider_order_provenance import is_fixture_firm, is_bound
            if is_fixture_firm(self.conn, firm_id) or (previous and is_bound(self.conn, order_id)):
                raise ValueError("Synthetic provider order is not a legacy checkout")
            if previous:
                verify_existing_selection(self.conn, order_id, tariff_selection)
            if not previous and tariff_selection is None and self.is_personal_firm(firm_id):
                from .versioned_tariff import current_effective_version
                if current_effective_version(self.conn,_iso(moment)) is not None:
                    raise ValueError("New tariff requires separate manual consent")
            if personal_limit and not previous:
                if mode != "manual" or not self.is_personal_firm(firm_id):
                    raise ValueError("Личный заказ недоступен.")
                if browser_single_pending and self.conn.execute(
                        "SELECT 1 FROM payment_orders WHERE firm_id=? AND mode='manual' "
                        "AND credited_until IS NULL AND COALESCE(provider_status,'')!='canceled' "
                        "AND refunded_amount='0.00' LIMIT 1", (firm_id,)).fetchone():
                    raise CheckoutPending("Сначала завершите прежний платёж.")
                # Проверка и INSERT в одной write-транзакции, также между
                # WSGI workers. Повтор существующего ID не создаёт новый заказ.
                count = self.conn.execute(
                    "SELECT COUNT(*) FROM payment_orders WHERE firm_id=? AND mode='manual' AND created_at>=?",
                    (firm_id, _iso(moment - timedelta(hours=1)))).fetchone()[0]
                if count >= 5:
                    raise CheckoutRateLimit("Слишком много новых заказов.")
            if not previous:
                self.conn.execute(
                    "INSERT INTO payment_orders(order_id,firm_id,provider,shop_id,amount,currency,"
                    "period_days,mode,save_method,method_fingerprint,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (order_id, *fields, _iso(moment)))
            order = self.payment_order(order_id)
            if not order or tuple(order[k] for k in ("firm_id","provider","shop_id","amount","currency",
                                                      "period_days","mode","save_method","method_fingerprint")) != fields:
                raise ValueError("Условия заказа уже зафиксированы.")
            if not previous and tariff_selection is not None:
                if not personal_limit or not browser_single_pending or not self.is_personal_firm(firm_id):
                    raise ValueError("Versioned fixture requires personal order limits")
                bind_new_selection(self.conn, order, tariff_selection)
            if consent_binding is not None:
                consent_binding.record(self,order_id,tariff_selection)
            self.conn.commit()
            return order
        except BaseException:
            self.conn.rollback()
            raise

    @staticmethod
    def verified_refund_amount(payment, order):
        value = payment.get("refunded_amount")
        if value is None:
            return Decimal("0.00")
        try:
            if not isinstance(value, dict) or value.get("currency") != order["currency"]:
                raise ValueError("Некорректная валюта возврата.")
            amount = Decimal(str(value.get("value")))
            if (not amount.is_finite() or amount < 0 or amount > Decimal(order["amount"])
                    or amount != amount.quantize(Decimal("0.01"))):
                raise ValueError("Некорректная сумма возврата.")
            return amount
        except (InvalidOperation, TypeError):
            raise ValueError("Некорректная сумма возврата.") from None

    def payment_review_pending(self, firm_id):
        return self.conn.execute(
            "SELECT 1 FROM payment_review_holds WHERE firm_id=? AND resolved_at IS NULL LIMIT 1",
            (firm_id,)).fetchone() is not None

    def resolve_payment_review(self, order_id, note, now=None):
        """Operator acknowledges a verified refund after determining entitlement.
        Does not extend, shorten, or unblock a manually blocked subscription.
        A larger subsequent refund reopens the hold.
        """
        if not isinstance(note, str) or not note.strip() or len(note) > 500:
            raise ValueError("Требуется причина сверки возврата.")
        cur = self.conn.execute(
            "UPDATE payment_review_holds SET resolved_at=?, resolution_note=? WHERE order_id=? AND resolved_at IS NULL",
            (_iso(now or _utcnow()), note.strip(), order_id))
        self.conn.commit()
        return cur.rowcount == 1

    def observe_order_payment(self, order_id, shop_id, payment):
        """Trusted provider GET observation; credit once, or record cancellation/refund.
        Caller must check that the fetched payment ID is exactly the requested one.
        """
        order = self.payment_order(order_id)
        if not order or order["provider"] != "yookassa" or not isinstance(payment, dict):
            raise ValueError("Заказ ЮKassa не найден.")
        status = payment.get("status")
        if status not in ("pending", "waiting_for_capture", "succeeded", "canceled"):
            raise ValueError("Неизвестный статус платежа.")
        if status == "succeeded" and payment.get("paid") is not True:
            raise ValueError("Платёж не завершён.")
        refunded = self.verified_refund_amount(payment, order)
        if refunded and status != "succeeded":
            raise ValueError("Возврат не соответствует статусу платежа.")
        return self.apply_order_payment(order_id, shop_id, payment,
                                        credit=status == "succeeded" and refunded == 0,
                                        observe=True)

    def apply_order_payment(self, order_id, shop_id, payment, credit=False, observe=False):
        """Проверка ответа провайдера и привязка ID/зачисление в одной транзакции.
        Вызывать только после HTTPS API с credentials данного магазина.
        """
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            order = self.payment_order(order_id)
            if not order or order["provider"] != "yookassa" or order["shop_id"] != str(shop_id):
                raise ValueError("Заказ ЮKassa не найден в данном магазине.")
            if not isinstance(payment, dict):
                raise ValueError("Некорректный ответ платёжного сервиса.")
            from .provider_order_provenance import is_bound
            if is_bound(self.conn, order_id):
                raise ValueError("Synthetic provider order is not a canonical payment")
            from .versioned_checkout_consent import is_consented
            if is_consented(self.conn, order_id):
                raise ValueError("Synthetic acknowledgement cannot settle payment")
            from .versioned_tariff import snapshot as tariff_snapshot, synthetic_versioned_enabled
            if tariff_snapshot(self.conn, order_id) is not None and (
                    not synthetic_versioned_enabled() or payment.get("test") is not True):
                raise ValueError("Versioned payment observation is synthetic-only")
            pid = payment.get("id")
            metadata, recipient, amount = (payment.get(k) for k in ("metadata", "recipient", "amount"))
            if (not isinstance(pid, str) or not pid or len(pid) > 256
                    or not isinstance(metadata, dict) or metadata.get("order_id") != order_id
                    or str(metadata.get("firm_id")) != str(order["firm_id"])
                    or not isinstance(recipient, dict) or str(recipient.get("account_id")) != order["shop_id"]
                    or not isinstance(amount, dict) or amount.get("currency") != order["currency"]):
                raise ValueError("Платёж не соответствует заказу.")
            try:
                price = Decimal(str(amount.get("value")))
                if not price.is_finite() or price != Decimal(order["amount"]):
                    raise ValueError("Сумма платежа не соответствует заказу.")
            except (InvalidOperation, TypeError):
                raise ValueError("Некорректная сумма платежа.") from None
            personal=self.is_personal_firm(order["firm_id"])
            method=payment.get("payment_method")
            if personal:
                # Historical credited orders from before the SBP-only policy may
                # still need refund reconciliation. This exception can only
                # record a refund/hold, never grant time or save a payment method.
                historical_refund=(bool(order["credited_until"]) and observe and not credit
                                   and self.verified_refund_amount(payment,order)>0)
                if not historical_refund:
                    if not isinstance(method,dict) or method.get("type")!="sbp":
                        raise ValueError("Личная подписка оплачивается только подтверждённым платежом СБП.")
                    if order["mode"]=="renew":
                        method_id=method.get("id")
                        if (not self.valid_payment_method_id(method_id) or
                                hashlib.sha256(method_id.encode("utf-8")).hexdigest()!=order["method_fingerprint"]):
                            raise ValueError("Способ автоплатежа не соответствует подтверждённой привязке.")
            if order["provider_payment_id"] not in (None, pid):
                raise ValueError("Заказ уже связан с другим платежом.")
            other = self.conn.execute("SELECT order_id FROM payment_orders WHERE provider=? AND provider_payment_id=?",
                                      ("yookassa", pid)).fetchone()
            if other and other["order_id"] != order_id:
                raise ValueError("Платёж уже связан с другим заказом.")
            self.conn.execute("UPDATE payment_orders SET provider_payment_id=? WHERE order_id=?", (pid, order_id))
            if observe or credit:
                current_refund = self.verified_refund_amount(payment, order)
                previous_refund = Decimal(order["refunded_amount"] or "0.00")
                if current_refund < previous_refund:
                    raise ValueError("Устаревшие данные о возврате.")
                provider_status = payment.get("status")
                if ((order["credited_until"] and provider_status != "succeeded") or
                        (order["provider_status"] in ("succeeded", "canceled") and provider_status != order["provider_status"])):
                    raise ValueError("Противоречащий конечный статус платежа.")
                moment = _iso(_utcnow())
                self.conn.execute("UPDATE payment_orders SET provider_status=?,refunded_amount=?,observed_at=? WHERE order_id=?",
                                  (provider_status, f"{current_refund:.2f}", moment, order_id))
                if current_refund > previous_refund and order["credited_until"]:
                    # Не вычитаем произвольные 30 дней: после платежа могли быть
                    # ручные продления/другие платежи. Удержание до сверки
                    # отдельно от ручной блокировки. Повтор события не открывает
                    # уже разрешённое удержание.
                    self.conn.execute(
                        "INSERT INTO payment_review_holds(order_id,firm_id,refunded_amount,created_at,updated_at) VALUES(?,?,?,?,?) "
                        "ON CONFLICT(order_id) DO UPDATE SET refunded_amount=excluded.refunded_amount,updated_at=excluded.updated_at,"
                        "resolved_at=NULL,resolution_note=NULL",
                        (order_id, order["firm_id"], f"{current_refund:.2f}", moment, moment))
            if credit:
                if payment.get("status") != "succeeded" or payment.get("paid") is not True:
                    raise ValueError("Платёж не завершён.")
                if current_refund or previous_refund:
                    raise ValueError("Платёж уже возвращён.")
                if not order["credited_until"]:
                    duplicate = self.conn.execute("SELECT 1 FROM payments WHERE provider=? AND ext_id=?",
                                                  ("yookassa", pid)).fetchone()
                    if duplicate:
                        raise ValueError("Платёж уже учтён вне этого заказа.")
                    new_until = self._record_payment_locked(order["firm_id"], "yookassa", pid,
                                                            order["amount"], order["period_days"])
                    self.conn.execute("UPDATE payment_orders SET credited_until=? WHERE order_id=?", (new_until, order_id))
                    method_id = (method["id"] if order["save_method"] and isinstance(method, dict)
                                 and method.get("saved") is True and self.valid_payment_method_id(method.get("id")) else None)
                    method_type = method.get("type") if method_id else None
                    if not isinstance(method_type, str) or not 0 < len(method_type) <= 64:
                        method_type = None
                    # A confirmed historical payment may settle, but its
                    # returned method cannot create or replace a commercial
                    # saved binding. Preserve old records for explicit revoke.
                    if personal:
                        method_id = method_type = None
                    self.conn.execute(
                        "UPDATE firms SET saved_payment_method_type=CASE WHEN ? IS NOT NULL THEN ? ELSE saved_payment_method_type END, "
                        "saved_payment_method_id=COALESCE(?,saved_payment_method_id), "
                        "renew_fail_count=0,last_renew_error=NULL WHERE id=?",
                        (method_id,method_type,method_id,order["firm_id"]))
                    if order["mode"] == "renew":
                        self.conn.execute(
                            "UPDATE renew_payments SET status='succeeded',payment_id=?,updated_at=? "
                            "WHERE firm_id=? AND idempotence_key=?",
                            (pid, _iso(_utcnow()), order["firm_id"], order_id))
            self.conn.commit()
            return self.payment_order(order_id)
        except BaseException:
            self.conn.rollback()
            raise

    # ---- журналы диагностики ----
    def add_diag(self, firm_id, install_id, app_version, kind, message):
        self.conn.execute(
            "INSERT INTO diag_logs(firm_id, install_id, received_at, app_version, kind, message) VALUES (?,?,?,?,?,?)",
            (firm_id, install_id, _iso(_utcnow()), app_version, kind, message))
        self.conn.commit()

    def add_bound_diag(self, install_id, key, app_version, kind, message):
        """Привязать отчёт только к установке с действующим, соответствующим ключом.

        Проверка и запись выполняются одним SQL-выражением: смена привязки между
        запросом и записью не может записать отчёт от чужого аккаунта.
        Истёкшая подписка или блокировка не лишают пользователя поддержки,
        но отозванный ключ не даёт отправлять отчёты от имени установки.
        """
        cur = self.conn.execute(
            "INSERT INTO diag_logs(firm_id, install_id, received_at, app_version, kind, message) "
            "SELECT i.firm_id, i.install_id, ?, ?, ?, ? "
            "FROM installations i JOIN activation_keys k ON k.key = i.key AND k.firm_id = i.firm_id "
            "WHERE i.install_id = ? AND i.key = ? AND k.status = 'active'",
            (_iso(_utcnow()), app_version, kind, message, install_id, key))
        self.conn.commit()
        return cur.rowcount == 1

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
