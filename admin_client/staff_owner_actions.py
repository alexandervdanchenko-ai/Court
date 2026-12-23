"""Synthetic-only owner license extension rehearsal using the existing staff API.

No live transport, credential input, cookie extraction, preview role selection, payment creation,
or server mutation contract changes. The authenticated Flask fixture and server audit are authoritative.
"""
from dataclasses import dataclass, field
import hashlib
import hmac
from html.parser import HTMLParser
import re
import secrets
from threading import RLock
from time import monotonic
from typing import Optional

from admin_client.staff_readonly import (
    AccountSummary, FIXTURE_ORIGIN, MAX_BODY, ReadOnlyStaffReader,
    StaffIdentity, StaffReadError, _email, _object, _positive, _rows, _stamp,
)

_REASONS = frozenset(("courtesy_extension", "pilot_extension", "technical_issue", "owner_decision"))
_CSRF = re.compile(r"[a-f0-9]{64}")
_CONFIRM_TTL = 180


class StaffActionError(RuntimeError):
    """Fixed client-safe error; never expose tokens, server details or credentials."""


@dataclass(frozen=True)
class ExtensionReview:
    actor: StaffIdentity
    account_id: int
    email: str
    expected_paid_until: Optional[str]
    expected_status: str
    days: int
    reason: str
    confirmation_token: str = field(repr=False)

    def __repr__(self):
        return "ExtensionReview(redacted)"


@dataclass(frozen=True)
class ExtensionResult:
    account_id: int
    before: Optional[str]
    after: str
    audit_id: int

    def __repr__(self):
        return "ExtensionResult(redacted)"


class _CsrfMeta(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.values = []

    def handle_starttag(self, tag, attrs):
        if tag != "meta":
            return
        names = [v for k, v in attrs if k == "name"]
        if "court-staff-csrf" not in names:
            return
        values = [v for k, v in attrs if k == "content"]
        if len(names) != 1 or len(values) != 1 or not isinstance(values[0], str):
            raise StaffActionError("Некорректная подтверждающая страница.")
        self.values.append(values[0])


class StaffFixtureOwnerActions:
    """One pending confirmation per fixture instance; consume even on uncertain outcome.

    Existing endpoint compares expected expiry under transaction and commits an audit row.
    The client never retries a POST; an unknown outcome requires a fresh read/review.
    This is not a durable cross-process idempotency key or a production transport.
    """
    def __init__(self, client):
        self._client = client
        self._lock = RLock()
        self._pending = None
        self._assert_fixture()
        self._reader = ReadOnlyStaffReader(client)

    def _assert_fixture(self):
        from flask.testing import FlaskClient
        from server.admincenter.staff import Staff
        from server.admincenter.storage import Storage

        client = self._client
        if type(client) is not FlaskClient:
            raise StaffActionError("Только локальная синтетическая проверка API.")
        app = client.application
        staff = app.config.get("STAFF")
        if (app.testing is not True or app.config.get("PUBLIC_BASE_URL") != FIXTURE_ORIGIN
                or app.config.get("STAFF_DASHBOARD_ENABLED") is not True
                or type(staff) is not Staff or type(staff.accounts.st) is not Storage
                or str(staff.accounts.st.path) != ":memory:"):
            raise StaffActionError("Только локальная синтетическая проверка API.")
        # Even a Flask test client must not point at a persistent/attached account database.
        try:
            if staff.db is not staff.accounts.st.conn:
                raise StaffActionError("Требуется синтетическая база в памяти.")
            rows = staff.db.execute("PRAGMA database_list").fetchall()
            if not rows or any(row[1] not in ("main", "temp") or row[2] for row in rows):
                raise StaffActionError("Требуется синтетическая база в памяти.")
            if not any(row[1] == "main" for row in rows):
                raise StaffActionError("Требуется синтетическая база в памяти.")
        except StaffActionError:
            raise
        except Exception:
            raise StaffActionError("Синтетическая база не подтверждена.") from None
        # The existing server handlers, not a local preview store, must be present.
        for endpoint, module in (("staff_license", "server.admincenter.staff"),
                                 ("staff_page", "server.admincenter.staff_pages")):
            if getattr(app.view_functions.get(endpoint), "__module__", None) != module:
                raise StaffActionError("Проверочные обработчики не подключены.")

    def _get(self, path):
        self._assert_fixture()
        if path not in ("/staff", "/api/staff/audit"):
            raise StaffActionError("Операция недоступна.")
        try:
            r = self._client.get(path, base_url=FIXTURE_ORIGIN, follow_redirects=False)
            if r.status_code in (401, 403):
                raise PermissionError("Требуется действующий сеанс владельца.")
            if r.status_code != 200 or len(r.get_data()) > MAX_BODY:
                raise StaffActionError("Проверочный API не подтвердил чтение.")
            return r
        except (PermissionError, StaffActionError):
            raise
        except Exception:
            raise StaffActionError("Проверочный API недоступен.") from None

    def _session(self):
        self._assert_fixture()
        try:
            actor = self._reader.identity()
            if actor.role != "owner":
                raise PermissionError("Действие доступно только владельцу.")
            r = self._get("/staff")
            parser = _CsrfMeta()
            parser.feed(r.get_data(as_text=True))
            parser.close()
            if len(parser.values) != 1 or not _CSRF.fullmatch(parser.values[0]):
                raise StaffActionError("Действующий сеанс не подтверждён.")
            csrf = parser.values[0]
            if self._reader.identity() != actor:
                raise PermissionError("Сеанс изменился; обновите кабинет.")
            fingerprint = hashlib.sha256(csrf.encode("ascii")).digest()
            return actor, csrf, fingerprint
        except StaffReadError:
            raise StaffActionError("Действующий синтетический сеанс не подтверждён.") from None

    def _account(self, email):
        try:
            page = self._reader.accounts_page(email=_email(email))
            if page.next_after is not None or len(page.accounts) != 1:
                raise StaffActionError("Уникальный синтетический аккаунт не подтверждён.")
            return page.accounts[0]
        except StaffReadError:
            raise StaffActionError("Синтетический аккаунт не подтверждён.") from None

    def _audit(self):
        try:
            data = _object(self._get("/api/staff/audit").get_json(), ("audit",))
            rows = _rows(data["audit"], 100)
            ids = set()
            checked = []
            for raw in rows:
                row = _object(raw, ("id","email","action","target","reason","before_value","after_value","created_at"))
                identifier = _positive(row["id"])
                _email(row["email"])
                if identifier in ids:
                    raise StaffActionError("Некорректный журнал.")
                ids.add(identifier)
                checked.append(row)
            return tuple(checked)
        except StaffReadError:
            raise StaffActionError("Журнал синтетического API не подтверждён.") from None
        except (TypeError, ValueError):
            raise StaffActionError("Некорректный журнал.") from None

    def prepare_extension(self, email, days, reason):
        with self._lock:
            self._pending = None
            if type(days) is not int or not 1 <= days <= 365 or not isinstance(reason, str) or reason not in _REASONS:
                raise StaffActionError("Укажите допустимый срок и основание продления.")
            actor, _csrf, fingerprint = self._session()
            account = self._account(email)
            actor2, _csrf2, fingerprint2 = self._session()
            if actor != actor2 or not hmac.compare_digest(fingerprint, fingerprint2):
                raise PermissionError("Сеанс изменился; обновите кабинет.")
            token = secrets.token_urlsafe(32)
            review = ExtensionReview(actor, account.id, account.email, account.paid_until,
                                     account.status, days, reason, token)
            self._pending = (review, fingerprint, account.auto_renew, monotonic() + _CONFIRM_TTL)
            return review

    def cancel(self):
        with self._lock:
            self._pending = None

    def confirm_extension(self, confirmation_token, *, approved=False):
        with self._lock:
            pending = self._pending
            self._pending = None  # one attempt, including denied/ambiguous results
            if (pending is None or approved is not True or not isinstance(confirmation_token, str)
                    or not re.fullmatch(r"[A-Za-z0-9_-]{43}", confirmation_token)
                    or not hmac.compare_digest(pending[0].confirmation_token, confirmation_token)
                    or monotonic() >= pending[3]):
                raise StaffActionError("Требуется новое явное подтверждение.")
            review, fingerprint, auto_renew, _expires = pending
            actor, _csrf, current_fingerprint = self._session()
            if actor != review.actor or not hmac.compare_digest(fingerprint, current_fingerprint):
                raise PermissionError("Сеанс изменился; обновите кабинет.")
            account = self._account(review.email)
            if (account.id != review.account_id or account.paid_until != review.expected_paid_until
                    or account.status != review.expected_status or account.auto_renew != auto_renew):
                raise StaffActionError("Данные изменились. Сформируйте новое подтверждение.")
            high_water = max((row["id"] for row in self._audit()), default=0)
            actor2, csrf2, fingerprint2 = self._session()
            if actor2 != actor or not hmac.compare_digest(fingerprint2, current_fingerprint):
                raise PermissionError("Сеанс изменился; обновите кабинет.")
            self._assert_fixture()
            try:
                response = self._client.post(
                    f"/api/staff/accounts/{review.account_id}/license",
                    base_url=FIXTURE_ORIGIN, follow_redirects=False,
                    headers={"Origin":FIXTURE_ORIGIN, "X-Court-Staff-CSRF":csrf2},
                    json={"action":"extend", "reason":review.reason, "days":review.days,
                          "expected_paid_until":review.expected_paid_until},
                )
                if response.status_code in (401, 403):
                    raise PermissionError("Владелец или сеанс не подтверждены.")
                if response.status_code != 200 or len(response.get_data()) > MAX_BODY or response.get_json() != {"ok":True}:
                    raise StaffActionError("Продление не подтверждено; обновите кабинет.")
            except (PermissionError, StaffActionError):
                raise
            except Exception:
                # The server may have acted before response failure. Never retry.
                raise StaffActionError("Результат не подтверждён; обновите кабинет.") from None
            try:
                actor3, _csrf3, fp3 = self._session()
                if actor3 != actor or not hmac.compare_digest(fp3, fingerprint):
                    raise StaffActionError("Сеанс или результат изменился; обновите кабинет.")
                current = self._account(review.email)
                after = _stamp(current.paid_until)
                if (current.id != review.account_id or current.status != review.expected_status
                        or current.auto_renew != auto_renew or (review.expected_paid_until is not None and after <= review.expected_paid_until)):
                    raise StaffActionError("Изменение не подтверждено; обновите кабинет.")
                matched = [row for row in self._audit() if row["id"] > high_water
                           and row["email"] == review.actor.email and row["target"] == str(review.account_id)
                           and row["action"] == "extend" and row["reason"] == review.reason
                           and row["before_value"] == review.expected_paid_until and row["after_value"] == after]
                if len(matched) != 1:
                    raise StaffActionError("Изменение или журнал не подтверждены; обновите кабинет.")
                return ExtensionResult(review.account_id, review.expected_paid_until, after, matched[0]["id"])
            except (StaffReadError, PermissionError):
                raise StaffActionError("Результат не подтверждён; обновите кабинет.") from None
