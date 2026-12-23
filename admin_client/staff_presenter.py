"""Read-only GUI presentation of the in-process synthetic staff API.

No network, authentication, browser, credentials, mutation or background
polling. This independent model is not connected to the released GUI.
A host clears the currently rendered rows before a manual action, then
replaces them with the complete returned view.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Tuple

from admin_client.staff_readonly import ReadOnlyStaffReader, StaffReadError, StaffIdentity


@dataclass(frozen=True)
class StaffPageView:
    identity: Optional[StaffIdentity] = None
    section: str = "accounts"
    headings: Tuple[str, ...] = ()
    rows: Tuple[Tuple[str, ...], ...] = ()
    payments_visible: bool = False
    next_available: bool = False
    notice: str = "Только тестовые данные — режим чтения."


_PAYMENT = {
    "pending": "Ожидает оплаты", "credited": "Зачислено",
    "reconciliation": "Требуется сверка", "canceled": "Отменено",
    "refunded": "Возврат",
}
_LEASE = {
    "blocked": "Заблокировано", "review": "Требуется проверка",
    "inactive": "Нет действующего права", "issued": "Разрешение выдано",
    "previous_session": "Прежний сеанс",
    "awaiting_desktop": "Ожидает проверки ПК",
}


def _utc_epoch(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _stamp(value):
    return f"{value} UTC" if value else "—"


class StaffFixturePresenter:
    """Single UI-thread, explicit actions only. Never append cached page rows."""

    def __init__(self, reader: ReadOnlyStaffReader):
        if type(reader) is not ReadOnlyStaffReader:
            raise TypeError("Требуется локальный проверочный адаптер.")
        self._reader = reader
        self.clear()

    def clear(self):
        self.view = StaffPageView()
        self._identity = None
        self._next = None
        self._email = None
        return self.view

    def show_accounts(self, email=None):
        return self._load("accounts", email=email)

    def show_payments(self):
        return self._load("payments")

    def next_page(self):
        if self._next is None:
            # Even a disabled/no-next action may not redisplay stale records.
            self.clear()
            self.view = StaffPageView(notice="Следующей страницы нет. Обновите список вручную.")
            return self.view
        return self._load(self.view.section, email=self._email, cursor=self._next,
                          expected_identity=self._identity)

    def _load(self, section, email=None, cursor=None, expected_identity=None):
        self.clear()  # No prior rows survive any error, role or session change.
        try:
            identity = self._reader.identity()
            if expected_identity is not None and identity != expected_identity:
                raise PermissionError()
            if section == "payments":
                if identity.role != "owner":
                    raise PermissionError()
                page = self._reader.payments_page(cursor=cursor)
                headings = ("Событие", "Аккаунт", "Сумма", "Оплата", "Разрешение ПК",
                            "Оплачено до", "Сверка")
                rows = tuple((_stamp(p.event_at), p.email, p.amount + " ₽",
                              _PAYMENT[p.payment_state], _LEASE[p.lease_state],
                              _stamp(p.paid_until), "Да" if p.payment_review else "Нет")
                             for p in page.payments)
                next_cursor = page.next
            else:
                page = self._reader.accounts_page(after=cursor if cursor is not None else 0,
                                                  email=email)
                headings = ("ID", "Аккаунт", "Статус", "Пробный срок", "Оплачено до",
                            "Автопродление", "Сеансы ПК", "Обращения")
                rows = tuple((str(a.id), a.email, "Активен" if a.status == "active" else "Заблокирован",
                              _utc_epoch(a.trial_until), _stamp(a.paid_until),
                              "Да" if a.auto_renew else "Нет", str(a.desktop_sessions),
                              str(a.open_reports)) for a in page.accounts)
                next_cursor = page.next_after
            if self._reader.identity() != identity:
                raise PermissionError()
        except PermissionError:
            self.view = StaffPageView(notice="Сеанс или право доступа изменились. Данные скрыты.")
            return self.view
        except (StaffReadError, ValueError, OverflowError, OSError):
            self.view = StaffPageView(notice="Проверочный API не подтвердил данные. Повторите вручную.")
            return self.view
        self._identity, self._next, self._email = identity, next_cursor, email
        self.view = StaffPageView(identity, section, headings, rows,
                                  identity.role == "owner", next_cursor is not None)
        return self.view
