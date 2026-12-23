"""Native personal cabinet: truthful local signed-state summary, no network."""
from . import license as LIC


_REASONS = {
    "not_activated": "Требуется вход в личный аккаунт.",
    "waiting_for_previous": "Ожидается завершение сеанса на другом компьютере.",
    "replaced": "Сеанс на этом ПК завершён: выполнен вход на другом компьютере.",
    "subscription_inactive": "Сервер не подтвердил активную подписку.",
    "signed_out": "Вход в личный аккаунт завершён.",
    "logout_pending": "Выполняется выход: ожидается завершение фоновых операций.",
    "invalid_signature": "Подписанное разрешение недействительно. Проверьте лицензию.",
    "other_install": "Разрешение предназначено для другой установки.",
    "server_blocked": "Доступ заблокирован сервером.",
    "no_paid_until": "В подписанном разрешении нет подтверждённого срока подписки.",
    "expired": "Срок подписки истёк по последнему подписанному разрешению.",
    "lease_expired": "Истёк срок офлайн-разрешения. Проверьте лицензию через интернет.",
}


def _date(value):
    dt = LIC._parse_dt(value) if isinstance(value, str) else None
    return dt.strftime("%d.%m.%Y %H:%M UTC") if dt else ""


def summary_text(db):
    """Render current local verification, not a live payment or trial claim.

    The existing desktop lease validates signature/install/profile/session and
    caps offline validity. Its tariff does not contain price/trial_until.
    Never infer a trial from paid_until or disclose raw tokens/license blobs.
    """
    if not LIC.COMMERCIAL_BUILD:
        return LIC.status_text(db)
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
    lines = [
        "Почта локального профиля (последний вход): " + (email or "Не указана"),
        "Состояние: " + state,
        "Срок подписки по подписанному разрешению: " + (paid or "Нет подтверждённых данных"),
        "Офлайн-разрешение до: " + (lease or "Нет подтверждённых данных"),
        "Базовый тариф: 30 дней, количество дел не ограничено. Актуальная цена — в личном кабинете.",
        ("Данные пробного периода и персональные условия: уточняются в веб-кабинете. "
         "Для актуального состояния нажмите «Проверить оплату и лицензию»."),
    ]
    return "\n".join(lines)
