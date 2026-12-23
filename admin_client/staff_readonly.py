"""Read-only rehearsal of existing staff JSON endpoints, in-process fixtures only.

No socket, real endpoint, credential input, token export, browser, or POST is
implemented here. The separately tested server remains the authority for MFA,
session validity and role. A future live transport is an independent approval.
"""
from dataclasses import dataclass
from datetime import datetime
import re
from typing import Optional, Tuple


FIXTURE_ORIGIN = "https://staff-fixture.invalid"
MAX_BODY = 1024 * 1024
MAX_ID = 2**63 - 1
_EMAIL = re.compile(r"[a-z0-9._%+\-]{1,64}@[a-z0-9.-]{1,190}\.invalid")
_STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}")
_MONEY = re.compile(r"[0-9]{1,16}\.[0-9]{2}")
_PAYMENT_STATES = frozenset(("pending", "credited", "reconciliation", "canceled", "refunded"))
_LEASE_STATES = frozenset(("blocked", "review", "inactive", "issued", "previous_session", "awaiting_desktop"))


class StaffReadError(RuntimeError):
    """Fixed client-safe error; never echoes arbitrary server data or credentials."""


def _positive(value, lower=1):
    if type(value) is not int or not lower <= value <= MAX_ID:
        raise StaffReadError("Некорректный идентификатор или страница.")
    return value


def _email(value):
    # The fixture adapter rejects even well-formed real e-mail addresses.
    if not isinstance(value, str) or not _EMAIL.fullmatch(value):
        raise StaffReadError("Допустимы только синтетические адреса .invalid.")
    return value


def _stamp(value, optional=False):
    if optional and value is None:
        return None
    if not isinstance(value, str) or not _STAMP.fullmatch(value):
        raise StaffReadError("Некорректная дата.")
    try:
        datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise StaffReadError("Некорректная дата.") from None
    return value


def _boolean(value):
    if type(value) is bool:
        return value
    if type(value) is int and value in (0, 1):
        return bool(value)
    raise StaffReadError("Некорректный признак.")


def _money(value):
    # Preserve exact decimal text; never round subscription amounts via float.
    if not isinstance(value, str) or not _MONEY.fullmatch(value):
        raise StaffReadError("Некорректная сумма.")
    return value


def _enum(value, expected):
    if not isinstance(value, str) or value not in expected:
        raise StaffReadError("Неизвестный статус.")
    return value


def _object(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise StaffReadError("Неизвестный формат ответа.")
    return value


def _rows(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise StaffReadError("Некорректная страница.")
    return value


@dataclass(frozen=True)
class StaffIdentity:
    email: str
    role: str


@dataclass(frozen=True)
class AccountSummary:
    id: int
    email: str
    trial_until: int
    paid_until: Optional[str]
    status: str
    auto_renew: bool
    open_reports: int
    desktop_sessions: int


@dataclass(frozen=True)
class AccountPage:
    accounts: Tuple[AccountSummary, ...]
    next_after: Optional[int]


@dataclass(frozen=True)
class PaymentCursor:
    before_at: str
    before_seq: int


@dataclass(frozen=True)
class PaymentEvent:
    event_at: str
    account_id: int
    email: str
    amount: str
    currency: str
    period_days: int
    mode: str
    created_at: str
    credited_at: Optional[str]
    credited_until: Optional[str]
    refunded_amount: str
    paid_until: Optional[str]
    payment_state: str
    payment_review: bool
    lease_state: str
    lease_until: Optional[int]


@dataclass(frozen=True)
class PaymentPage:
    payments: Tuple[PaymentEvent, ...]
    next: Optional[PaymentCursor]


class ReadOnlyStaffReader:
    """Existing Flask test client with an already authenticated synthetic session.

    The caller cannot supply an origin, auth token, URL, credential or HTTP
    verb. No role is chosen locally: /me and the actual server route enforce it.
    No stale response is cached across calls or authorization failures.
    """
    def __init__(self, client):
        # Flask is needed only for a development fixture. The offline desktop
        # preview remains independent of Flask and never imports this adapter.
        self._client = client
        self._assert_fixture()

    def _assert_fixture(self):
        from flask.testing import FlaskClient
        client = self._client
        if (not isinstance(client, FlaskClient)
                or client.application.testing is not True
                or client.application.config.get("PUBLIC_BASE_URL") != FIXTURE_ORIGIN):
            raise StaffReadError("Только локальная синтетическая проверка API.")

    def _get(self, path, query=None):
        self._assert_fixture()
        if path not in ("/api/staff/me", "/api/staff/accounts", "/api/staff/payments"):
            raise StaffReadError("Операция недоступна в режиме чтения.")
        try:
            response = self._client.get(path, query_string=query or {},
                                        base_url=FIXTURE_ORIGIN, follow_redirects=False)
        except Exception:
            raise StaffReadError("Локальный проверочный API недоступен.") from None
        if response.status_code in (401, 403):
            raise PermissionError("Требуется действующий сеанс и соответствующая роль.")
        if response.status_code != 200 or len(response.get_data()) > MAX_BODY:
            raise StaffReadError("Локальный проверочный API не подтвердил чтение.")
        try:
            data = response.get_json()
        except (TypeError, ValueError):
            raise StaffReadError("Некорректный ответ API.") from None
        if not isinstance(data, dict):
            raise StaffReadError("Некорректный ответ API.")
        return data

    def identity(self):
        data = _object(self._get("/api/staff/me"), ("email", "role"))
        return StaffIdentity(_email(data["email"]), _enum(data["role"], ("owner", "support")))

    def accounts_page(self, after=0, email=None):
        self.identity()
        query = {"after": _positive(after, 0)}
        if email is not None:
            query["email"] = _email(email)
        data = _object(self._get("/api/staff/accounts", query), ("accounts",))
        result = []
        last = after
        keys = ("id", "email", "trial_until", "paid_until", "status", "auto_renew", "open_reports", "desktop_sessions")
        for raw in _rows(data["accounts"], 50):
            row = _object(raw, keys)
            account = AccountSummary(
                _positive(row["id"]), _email(row["email"]),
                _positive(row["trial_until"]), _stamp(row["paid_until"], True),
                _enum(row["status"], ("active", "blocked")), _boolean(row["auto_renew"]),
                _positive(row["open_reports"], 0), _positive(row["desktop_sessions"], 0),
            )
            if account.id <= last or (email is not None and account.email != email):
                raise StaffReadError("Нарушена последовательность списка аккаунтов.")
            result.append(account)
            last = account.id
        # A full page may have another page (possibly empty); never silently truncate.
        return AccountPage(tuple(result), last if len(result) == 50 else None)

    def payments_page(self, limit=30, cursor=None):
        if self.identity().role != "owner":
            raise PermissionError("Глобальная лента платежей доступна только владельцу.")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise StaffReadError("Некорректный размер страницы.")
        query = {"limit": limit}
        if cursor is not None:
            if type(cursor) is not PaymentCursor:
                raise StaffReadError("Некорректный указатель страницы.")
            query.update(before_at=_stamp(cursor.before_at), before_seq=_positive(cursor.before_seq))
        data = _object(self._get("/api/staff/payments", query), ("payments", "next"))
        result = []
        keys = ("event_at","account_id","email","amount","currency","period_days","mode","created_at",
                "credited_at","credited_until","refunded_amount","paid_until","payment_state",
                "payment_review","lease_state","lease_until")
        last_stamp = cursor.before_at if cursor is not None else None
        for raw in _rows(data["payments"], limit):
            row = _object(raw, keys)
            item = PaymentEvent(
                _stamp(row["event_at"]), _positive(row["account_id"]), _email(row["email"]),
                _money(row["amount"]), _enum(row["currency"], ("RUB",)),
                _positive(row["period_days"]), _enum(row["mode"], ("manual", "renew")),
                _stamp(row["created_at"]), _stamp(row["credited_at"], True), _stamp(row["credited_until"], True),
                _money(row["refunded_amount"]), _stamp(row["paid_until"], True),
                _enum(row["payment_state"], _PAYMENT_STATES), _boolean(row["payment_review"]),
                _enum(row["lease_state"], _LEASE_STATES),
                None if row["lease_until"] is None else _positive(row["lease_until"]),
            )
            if last_stamp is not None and item.event_at > last_stamp:
                raise StaffReadError("Нарушена последовательность платежей.")
            last_stamp = item.event_at
            result.append(item)
        next_cursor = None
        if data["next"] is not None:
            raw = _object(data["next"], ("before_at","before_seq"))
            next_cursor = PaymentCursor(_stamp(raw["before_at"]), _positive(raw["before_seq"]))
            if (len(result) != limit or next_cursor.before_at != result[-1].event_at
                    or (cursor is not None and (next_cursor.before_at,next_cursor.before_seq) >= (cursor.before_at,cursor.before_seq))):
                raise StaffReadError("Некорректный следующий указатель платежей.")
        return PaymentPage(tuple(result), next_cursor)
