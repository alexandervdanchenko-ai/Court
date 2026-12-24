"""Единый центр капчи и ручных проверок встроенного браузера.

Модуль хранит только техническое состояние очереди. Проверку проходит человек;
обход капчи, передача страниц, cookie и профиля браузера здесь не выполняются.
Вызывающая сторона продолжает работу с чекпоинта и сама применяет его для
идемпотентного сохранения событий и документов.
"""
import json
import math
import sqlite3
import time
from datetime import datetime


NONE, WAITING, PASSED, EXPIRED, SUSPENDED = "none", "waiting", "passed", "expired", "suspended"
STATES = (NONE, WAITING, PASSED, EXPIRED, SUSPENDED)

CAPTCHA, SESSION_EXPIRED, SITE_DOWN, LAYOUT_CHANGED = "captcha", "session_expired", "site_down", "layout_changed"
REASONS = (CAPTCHA, SESSION_EXPIRED, SITE_DOWN, LAYOUT_CHANGED)

SCHEMA = """
CREATE TABLE IF NOT EXISTS captcha_requests (
    site TEXT PRIMARY KEY,          -- постоянный ключ источника, не адрес страницы
    state TEXT NOT NULL,
    case_ids TEXT NOT NULL DEFAULT '[]',
    reason TEXT,
    requested_at REAL,
    updated_at REAL,
    expires_at REAL,
    next_attempt REAL,
    retries INTEGER NOT NULL DEFAULT 0,
    checkpoint TEXT,                -- только позиция очереди, без страниц, cookie и профиля
    last_ok REAL,
    last_notice_at REAL
);
CREATE TABLE IF NOT EXISTS captcha_notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site TEXT NOT NULL,
    case_count INTEGER NOT NULL,
    reason TEXT,
    state TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


def _stamp(value=None):
    if value is None:
        return time.time()
    if isinstance(value, datetime):
        return value.timestamp()
    return float(value)


def _site_key(site):
    site = (site or "").strip()
    if not site:
        raise ValueError("не указан сайт ручной проверки")
    return site


def _reason_key(reason):
    if reason not in REASONS:
        raise ValueError("неизвестная причина ручной проверки: " + str(reason))
    return reason


def _ids(values):
    if values is None:
        return []
    if isinstance(values, (int, str)) and not isinstance(values, bool):
        values = [values]
    out, seen = [], set()
    for value in values:
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise TypeError("идентификатор дела должен быть целым числом или строкой")
        key = type(value).__name__, str(value)
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out


def _same_id(left, right):
    return type(left) is type(right) and left == right


def _checkpoint_json(value):
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class CaptchaCenter:
    """Состояния и очередь ручных проверок, сохраняемые в общей базе SQLite.

    Интервалы задаются в секундах. Первая пауза после истечения ожидания равна
    ``backoff_base``, затем удваивается до ``backoff_cap``. ``remind_after=0``
    отключает периодические напоминания. Все операции с временем принимают
    ``now`` (число секунд или datetime), поэтому тестам не нужны ожидания.
    """

    def __init__(self, db, *, timeout=15 * 60, backoff_base=5 * 60,
                 backoff_cap=24 * 60 * 60, remind_after=60 * 60):
        self.db = db
        self.conn = db if isinstance(db, sqlite3.Connection) else db.conn
        self.timeout = self._interval(timeout, "timeout")
        self.backoff_base = self._interval(backoff_base, "backoff_base")
        self.backoff_cap = self._interval(backoff_cap, "backoff_cap")
        self.remind_after = self._interval(remind_after, "remind_after")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    @staticmethod
    def _interval(value, name):
        value = float(value)
        if value < 0 or not math.isfinite(value):
            raise ValueError(f"{name} должен быть конечным неотрицательным числом секунд")
        return value

    def _row(self, site):
        return self.conn.execute("SELECT * FROM captcha_requests WHERE site = ?", (site,)).fetchone()

    @staticmethod
    def _case_list(row):
        return json.loads(row["case_ids"] or "[]")

    def _public(self, row):
        """Безопасное представление: идентификаторы дел и чекпоинт не выходят наружу."""
        if row is None:
            return {"site": None, "state": NONE, "case_count": 0, "reason": None,
                    "requested_at": None, "updated_at": None, "expires_at": None,
                    "next_attempt": None, "last_ok": None}
        return {"site": row["site"], "state": row["state"], "case_count": len(self._case_list(row)),
                "reason": row["reason"], "requested_at": row["requested_at"],
                "updated_at": row["updated_at"], "expires_at": row["expires_at"],
                "next_attempt": row["next_attempt"], "last_ok": row["last_ok"]}

    def _notify(self, site, state, now):
        """Поставить уведомление, не дублируя ещё не выданное для того же состояния."""
        row = self._row(site)
        count, reason = len(self._case_list(row)), row["reason"]
        old = self.conn.execute("SELECT id FROM captcha_notifications WHERE site = ? AND state = ?",
                                (site, state)).fetchone()
        if old:
            self.conn.execute("UPDATE captcha_notifications SET case_count = ?, reason = ? WHERE id = ?",
                              (count, reason, old["id"]))
            return False
        self.conn.execute("INSERT INTO captcha_notifications(site, case_count, reason, state, created_at) "
                          "VALUES (?,?,?,?,?)", (site, count, reason, state, now))
        self.conn.execute("UPDATE captcha_requests SET last_notice_at = ? WHERE site = ?", (now, site))
        return True

    def _refresh_queued(self, site, state):
        """Ещё не показанное уведомление отражает актуальное число дел и причину."""
        row = self._row(site)
        self.conn.execute("UPDATE captcha_notifications SET case_count = ?, reason = ? WHERE site = ? AND state = ?",
                          (len(self._case_list(row)), row["reason"], site, state))

    def request_manual(self, site, case_ids, reason=CAPTCHA, checkpoint=None, now=None):
        """Зарегистрировать ручную проверку или дополнить существующий запрос сайта.

        Повтор для активного запроса объединяет дела без дублей, обновляет причину
        и (если передан) чекпоинт, но не продлевает ожидание и не создаёт новое
        уведомление. До ``next_attempt`` повтор не снимает паузу после истечения.
        """
        site, reason, now = _site_key(site), _reason_key(reason), _stamp(now)
        new_ids, new_checkpoint = _ids(case_ids), _checkpoint_json(checkpoint)
        row = self._row(site)
        if row is None:
            self.conn.execute(
                "INSERT INTO captcha_requests(site, state, case_ids, reason, requested_at, updated_at, expires_at, "
                "next_attempt, retries, checkpoint) VALUES (?,?,?,?,?,?,?,NULL,0,?)",
                (site, WAITING, json.dumps(new_ids, ensure_ascii=False), reason, now, now,
                 now + self.timeout, new_checkpoint))
            self._notify(site, WAITING, now)
        elif row["state"] in (NONE, PASSED):
            # Новый цикл: старые дела и чекпоинт не подмешиваются, last_ok сохраняется.
            self.conn.execute(
                "UPDATE captcha_requests SET state = ?, case_ids = ?, reason = ?, requested_at = ?, updated_at = ?, "
                "expires_at = ?, next_attempt = NULL, retries = 0, checkpoint = ? WHERE site = ?",
                (WAITING, json.dumps(new_ids, ensure_ascii=False), reason, now, now,
                 now + self.timeout, new_checkpoint, site))
            self._notify(site, WAITING, now)
        elif row["state"] == EXPIRED and (row["next_attempt"] is None or now >= row["next_attempt"]):
            ids = self._case_list(row) + [x for x in new_ids if not any(_same_id(x, y) for y in self._case_list(row))]
            saved_checkpoint = new_checkpoint if checkpoint is not None else row["checkpoint"]
            self.conn.execute(
                "UPDATE captcha_requests SET state = ?, case_ids = ?, reason = ?, requested_at = ?, updated_at = ?, "
                "expires_at = ?, next_attempt = NULL, checkpoint = ? WHERE site = ?",
                (WAITING, json.dumps(ids, ensure_ascii=False), reason, now, now,
                 now + self.timeout, saved_checkpoint, site))
            self._notify(site, WAITING, now)
        else:
            # waiting, suspended либо expired до next_attempt: задачи накапливаются, состояние не дёргается.
            old_ids = self._case_list(row)
            ids = old_ids + [x for x in new_ids if not any(_same_id(x, y) for y in old_ids)]
            saved_checkpoint = new_checkpoint if checkpoint is not None else row["checkpoint"]
            self.conn.execute("UPDATE captcha_requests SET case_ids = ?, reason = ?, updated_at = ?, checkpoint = ? "
                              "WHERE site = ?", (json.dumps(ids, ensure_ascii=False), reason, now,
                                                saved_checkpoint, site))
            self._refresh_queued(site, row["state"])
        self.conn.commit()
        return self.site_status(site)

    def pending(self, site=None):
        """Очередь «Требуют действия»: только ожидающие человека, в порядке запроса."""
        if site is None:
            rows = self.conn.execute("SELECT * FROM captcha_requests WHERE state = ? "
                                     "ORDER BY requested_at, site", (WAITING,)).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM captcha_requests WHERE state = ? AND site = ? "
                                     "ORDER BY requested_at, site", (WAITING, _site_key(site))).fetchall()
        return [self._public(row) for row in rows]

    def next_to_show(self, now=None):
        """Единственный самый ранний запрос для вывода вкладки на передний план."""
        if now is not None:
            self.tick(now)
        rows = self.pending()
        return rows[0] if rows else None

    def site_status(self, site):
        """Безопасное состояние сайта; для ещё не встречавшегося сайта — ``none``."""
        site = _site_key(site)
        status = self._public(self._row(site))
        status["site"] = site
        return status

    def case_status(self, case_id):
        """Состояние дела для карточки и время последней успешной проверки."""
        _ids([case_id])  # проверка типа без обращения к основной таблице дел
        found = None
        rows = self.conn.execute("SELECT * FROM captcha_requests ORDER BY requested_at, site").fetchall()
        for row in rows:
            if any(_same_id(case_id, value) for value in self._case_list(row)):
                if row["state"] in (WAITING, EXPIRED, SUSPENDED):
                    found = row
                    break
                found = found or row
        status = self._public(found)
        # Время обычной успешной проверки уже хранится в реестре дел; таблица cases
        # здесь только читается. В изолированной базе без неё используется last_ok центра.
        try:
            case = self.conn.execute("SELECT last_ok FROM cases WHERE id = ?", (case_id,)).fetchone()
        except sqlite3.Error:
            case = None
        if case is not None and case["last_ok"]:
            status["last_ok"] = case["last_ok"]
        status["text"] = "Ожидает проверки браузера" if found is not None \
            and found["state"] in (WAITING, EXPIRED, SUSPENDED) else ""
        return status

    def case_status_many(self, cases):
        """One ordered local queue read for a registry snapshot.

        `cases` supplies the already-read id and last_ok columns. Preserve
        case_status's type-exact membership, first blocking site (otherwise
        first site), public fields and registry last_ok override. No queue
        state or checkpoint is changed or exposed.
        """
        wanted = {}
        for case in cases:
            cid = case["id"]
            _ids([cid])
            wanted[(type(cid), cid)] = (cid, case["last_ok"])
        if not wanted:
            return {}
        blocking = (WAITING, EXPIRED, SUSPENDED)
        selected = {}
        for row in self.conn.execute("SELECT * FROM captcha_requests ORDER BY requested_at, site"):
            ids = self._case_list(row)
            if not isinstance(ids, list):
                # Registry wrapper falls back to the exact legacy per-case
                # behavior for damaged state instead of hiding good rows.
                raise ValueError("invalid captcha case list")
            public = self._public(row)
            for value in ids:
                if type(value) not in (int, str):
                    continue
                key = (type(value), value)
                if key not in wanted:
                    continue
                prior = selected.get(key)
                if prior is None or (row["state"] in blocking and prior["state"] not in blocking):
                    selected[key] = public
        result = {}
        empty = self._public(None)
        for key, (cid, last_ok) in wanted.items():
            status = dict(selected.get(key, empty))
            if last_ok:
                status["last_ok"] = last_ok
            status["text"] = "Ожидает проверки браузера" if status["state"] in blocking else ""
            result[cid] = status
        return result

    def is_site_paused(self, site, now=None):
        """Пауза относится только к этому сайту; после next_attempt очередь можно продолжить."""
        row = self._row(_site_key(site))
        if row is None:
            return False
        if row["state"] in (WAITING, SUSPENDED):
            return True
        return row["state"] == EXPIRED and (row["next_attempt"] is None or _stamp(now) < row["next_attempt"])

    def _delay(self, retries):
        if not self.backoff_base or not self.backoff_cap:
            return 0.0
        delay = self.backoff_base
        for _ in range(retries):
            if delay >= self.backoff_cap:
                break
            delay = min(self.backoff_cap, delay * 2)
        return min(delay, self.backoff_cap)

    def _expire(self, row, now):
        site, retries = row["site"], row["retries"]
        next_attempt = now + self._delay(retries)
        self.conn.execute("UPDATE captcha_requests SET state = ?, updated_at = ?, expires_at = NULL, "
                          "next_attempt = ?, retries = ? WHERE site = ?",
                          (EXPIRED, now, next_attempt, retries + 1, site))
        self._notify(site, EXPIRED, now)
        return site

    def mark_expired(self, site, now=None):
        """Немедленно перевести ожидание в expired, сохранив дела и чекпоинт."""
        site, now = _site_key(site), _stamp(now)
        row = self._row(site)
        if row is None or row["state"] != WAITING:
            return self.site_status(site)
        self._expire(row, now)
        self.conn.commit()
        return self.site_status(site)

    def tick(self, now=None):
        """Истечь просроченные ожидания и создать настроенные напоминания.

        Возвращает ключи сайтов, переведённых в expired на этом шаге. Метод не
        обращается к сайтам и не запускает повторные запросы сам.
        """
        now = _stamp(now)
        expired = []
        rows = self.conn.execute("SELECT * FROM captcha_requests WHERE state = ?", (WAITING,)).fetchall()
        for row in rows:
            if row["expires_at"] is not None and now >= row["expires_at"]:
                expired.append(self._expire(row, now))
        if self.remind_after:
            rows = self.conn.execute("SELECT * FROM captcha_requests WHERE state = ?", (WAITING,)).fetchall()
            for row in rows:
                last = row["last_notice_at"] if row["last_notice_at"] is not None else row["requested_at"]
                if last is not None and now - last >= self.remind_after:
                    self._notify(row["site"], WAITING, now)
        self.conn.commit()
        return expired

    def mark_passed(self, site, now=None):
        """Отметить проверку пройденной и вернуть сохранённый JSON-чекпоинт.

        Повторный вызов идемпотентен: время успеха не меняется и уведомление не
        дублируется. Чекпоинт не удаляется, чтобы перезапуск после passed не
        потерял точку продолжения до фактического завершения очереди.
        """
        site, now = _site_key(site), _stamp(now)
        row = self._row(site)
        if row is None:
            return None
        if row["state"] != PASSED:
            self.conn.execute("UPDATE captcha_requests SET state = ?, updated_at = ?, expires_at = NULL, "
                              "next_attempt = NULL, retries = 0, last_ok = ? WHERE site = ?",
                              (PASSED, now, now, site))
            self._notify(site, PASSED, now)
            self.conn.commit()
        return json.loads(row["checkpoint"]) if row["checkpoint"] else None

    def mark_suspended(self, site, reason=SITE_DOWN, now=None):
        """Приостановить один сайт до ручного восстановления, не затрагивая остальные."""
        site, reason, now = _site_key(site), _reason_key(reason), _stamp(now)
        row = self._row(site)
        if row is None:
            self.conn.execute("INSERT INTO captcha_requests(site, state, case_ids, reason, requested_at, updated_at) "
                              "VALUES (?,?, '[]', ?, ?, ?)", (site, SUSPENDED, reason, now, now))
            self._notify(site, SUSPENDED, now)
        elif row["state"] != SUSPENDED:
            self.conn.execute("UPDATE captcha_requests SET state = ?, reason = ?, updated_at = ?, expires_at = NULL, "
                              "next_attempt = NULL WHERE site = ?", (SUSPENDED, reason, now, site))
            self._notify(site, SUSPENDED, now)
        else:
            self.conn.execute("UPDATE captcha_requests SET reason = ?, updated_at = ? WHERE site = ?",
                              (reason, now, site))
            self._refresh_queued(site, SUSPENDED)
        self.conn.commit()
        return self.site_status(site)

    def pop_notifications(self):
        """Забрать новые уведомления один раз; наружу выходят только сайт, число дел и причина.

        Состояние и время для текста окна можно получить через site_status: так
        уведомления не содержат чекпоинтов, идентификаторов дел и данных браузера.
        """
        rows = self.conn.execute("SELECT * FROM captcha_notifications ORDER BY id").fetchall()
        if not rows:
            return []
        ids = [row["id"] for row in rows]
        self.conn.execute(f"DELETE FROM captcha_notifications WHERE id IN ({','.join('?' * len(ids))})", ids)
        self.conn.commit()
        return [{"site": row["site"], "case_count": row["case_count"], "reason": row["reason"]} for row in rows]


def registry_case_statuses(center, cases):
    """Registry read-only snapshot; damaged or older centers retain legacy isolation."""
    if center is None:
        return {}
    # db.cases() supplies a list; retain all cases including filtered/archived
    # ones because captcha_case_ids() uses the same snapshot to resume work.
    cases = list(cases)
    try:
        result = center.case_status_many(cases)
        if not isinstance(result, dict):
            raise TypeError("invalid captcha status batch")
        return result
    except Exception:  # noqa — each legacy status remains independently isolated
        result = {}
        for case in cases:
            try:
                result[case["id"]] = center.case_status(case["id"])
            except Exception:
                pass
        return result
