"""Native personal cabinet: truthful local signed-state summary, no network."""
from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from . import license as LIC
from .desktop_entitlement_display import COMPLIMENTARY_LABEL


def trusted_cabinet_url(configured_origin):
    """Construct only the build's fixed HTTPS /account; never a bank URL.

    This checks syntax and the configured destination, not a certificate or
    a provider settlement. The OS browser performs TLS validation on open.
    Caller must supply the trusted commercial build origin, not user input.
    """
    if (not isinstance(configured_origin, str) or not configured_origin.startswith("https://")
            or any(ord(ch) < 33 or ord(ch) > 126 or ch == "\\" for ch in configured_origin)):
        raise ValueError("Invalid cabinet origin")
    try:
        p = urlsplit(configured_origin)
        host = p.hostname or ""
        if (p.scheme != "https" or p.port not in (None, 443) or p.username is not None
                or p.password is not None or p.path not in ("", "/") or p.query or p.fragment
                or "?" in configured_origin or "#" in configured_origin
                or p.netloc.lower() not in (host, host + ":443") or len(host) > 253
                or len(host.split(".")) < 2 or not host.split(".")[-1][0:1].isalpha()
                or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                       for label in host.split("."))):
            raise ValueError("Invalid cabinet origin")
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Invalid cabinet origin") from None
    return "https://" + host + "/account"


_REASONS = {
    "not_activated": "Требуется вход в личный аккаунт.",
    "waiting_for_previous": "Ожидается завершение сеанса на другом компьютере.",
    "replaced": "Сеанс на этом ПК завершён: выполнен вход на другом компьютере.",
    "subscription_inactive": "Сервер не подтвердил активный доступ.",
    "signed_out": "Вход в личный аккаунт завершён.",
    "logout_pending": "Выполняется выход: ожидается завершение фоновых операций.",
    "invalid_signature": "Подписанное разрешение недействительно. Проверьте лицензию.",
    "other_install": "Разрешение предназначено для другой установки.",
    "server_blocked": "Доступ заблокирован сервером.",
    "no_paid_until": "В подписанном разрешении нет подтверждённого срока доступа.",
    "expired": "Срок доступа истёк по последнему подписанному разрешению.",
    "lease_expired": "Истёк срок офлайн-разрешения. Проверьте лицензию через интернет.",
}


def _date(value):
    dt = LIC._parse_dt(value) if isinstance(value, str) else None
    return dt.strftime("%d.%m.%Y %H:%M UTC") if dt else ""


@dataclass(frozen=True)
class CabinetSnapshot:
    email: str
    state: str
    paid: str
    lease: str
    blocked: bool
    phase: str = "Уточнить в веб-кабинете"
    phase_ttl_ms: int = 0

    @property
    def complimentary(self):
        return not self.blocked and self.phase_ttl_ms > 0 and self.phase == COMPLIMENTARY_LABEL

    def text(self):
        email, state, paid, lease = self.email, self.state, self.paid, self.lease
        lines = [
            "Почта локального профиля (последний вход): " + (email or "Не указана"),
            "Состояние: " + state,
        ]
        if not self.complimentary:
            lines.append("Срок доступа по подписанному разрешению: " + (paid or "Нет подтверждённых данных"))
        lines.extend([
            "Офлайн-разрешение до: " + (lease or "Нет подтверждённых данных"),
            "Период доступа (последняя проверка): " + self.phase,
        ])
        if self.complimentary:
            lines.append("Для актуального состояния нажмите «Проверить оплату и лицензию».")
            return "\n".join(lines)
        lines.extend([
            "Базовый тариф: 30 дней, количество дел не ограничено. Актуальная цена — в личном кабинете.",
            ("7 дней бесплатно после регистрации. По желанию можно оплатить сразу: после подтверждения начинается оплаченный период 30 дней вместо остатка пробного. Подробные персональные условия — только в веб-кабинете. "
             "Для актуального состояния нажмите «Проверить оплату и лицензию»."),
        ])
        return "\n".join(lines)


def cabinet_snapshot(db):
    """Structured, locally verified data. No network or trial/price inference."""
    try:
        # Exactly one evaluation of the existing authority. No GET, polling,
        # additional license creation, or session mutation in this view.
        blocked, reason, payload = LIC._evaluate(db)
        email = LIC._profile_email(db.get_setting(LIC.SETTING_ACCOUNT_EMAIL, ""))
    except Exception:
        blocked, reason, payload, email = True, "unknown", None, ""
    verified_reason = ((not blocked and not reason) or
                       (blocked and reason in ("expired", "lease_expired", "server_blocked", "no_paid_until")))
    payload = (payload if verified_reason and isinstance(payload, dict)
               and payload.get("account_kind") == "personal"
               and payload.get("format") == "courtmon-license/1" else {})
    paid = _date(payload.get("paid_until"))
    lease = _date(payload.get("lease_until"))
    if not blocked and (not payload or not paid or not lease):
        blocked, reason = True, "unknown"
    state = (_REASONS.get(reason, "Не удалось подтвердить состояние. Проверьте лицензию.")
             if blocked else "Доступ активен по подписанному разрешению.")
    phase, ttl = "Уточнить в веб-кабинете", 0
    try:
        from .desktop_entitlement_display import current
        iid = db.get_setting("install_id", "")
        if iid:
            phase, ttl = current(LIC._secure_account_token(db), iid, blocked, reason, payload, LIC._utcnow())
    except Exception:
        pass
    return CabinetSnapshot(email, state, paid, lease, blocked, phase, ttl)


def summary_text(db):
    """Compatibility text for the modal lock and previous local callers."""
    if not LIC.COMMERCIAL_BUILD:
        return LIC.status_text(db)
    return cabinet_snapshot(db).text()
