"""Автопродление подписок и события dunning.

Модуль не запускает собственный цикл: ``run_auto_renew`` вызывается внешним планировщиком (cron/systemd timer),
а ``pending_notifications`` возвращает JSON-совместимые события для отдельного канала доставки.
"""
import hashlib
import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import requests

from .app import _tariff
from .storage import Storage
from .yookassa import YooKassaFetchError, create_payment
from .fiscal_contract import new_payment_creation_allowed

MAX_RENEW_FAILURES = 5
RENEW_WINDOW_DAYS = 3


def _utc(now=None):
    value = now or datetime.now(timezone.utc)
    if value.tzinfo is not None:
        value = value.astimezone(timezone.utc).replace(tzinfo=None)
    return value.replace(microsecond=0)


def _iso(value):
    return value.strftime("%Y-%m-%d %H:%M:%S")


def renew_idempotence_key(firm_id, period_end, attempt=1):
    """Детерминированный ключ фирмы, периода и номера подтверждённо отклонённой попытки."""
    digest = hashlib.sha256(f"{firm_id}:{period_end}:{int(attempt)}".encode("utf-8")).hexdigest()
    return f"courtmon-renew-{digest[:48]}"       # 63 символа: укладывается в лимит ЮKassa


def _price_and_period(firm):
    tariff = _tariff(firm)
    amount = Decimal(str(tariff.get("price")))
    period = int(tariff.get("period_days", 30))
    if not amount.is_finite() or amount <= 0 or amount != amount.quantize(Decimal("0.01")) or period <= 0:
        raise ValueError("Некорректная цена или период тарифа")
    return f"{amount:.2f}", period


def _retry_delay(fail_count):
    # После неудач 1..5 пауза 1, 2, 4, 8 и 16 часов соответственно.
    return timedelta(hours=2 ** max(0, min(MAX_RENEW_FAILURES, int(fail_count)) - 1))


def run_auto_renew(store, fetch=None, now=None, days=RENEW_WINDOW_DAYS):
    """Выполнить один проход автосписаний и вернуть список результатов по обработанным фирмам.

    ``fetch`` имеет сигнатуру ``yookassa.create_payment`` и внедряется в тестах без сети. Секреты берутся
    только из окружения. Продление выполняется исключительно для ответа со статусом ``succeeded``; для
    ``pending``/``waiting_for_capture`` продление выполнит существующий webhook. Для одного ``firm_id`` и
    ``paid_until`` ключ детерминирован, журнал ``renew_payments`` блокирует повторный запрос, пока предыдущий
    платёж создаётся, ожидает подтверждения или уже оплачен. После сетевой ошибки используется прежний ключ;
    только подтверждённый ``canceled`` открывает следующую детерминированную попытку с новым ключом.
    """
    moment = _utc(now)
    create = fetch or create_payment
    shop_id = os.environ.get("YOOKASSA_SHOP_ID", "")
    secret_key = os.environ.get("YOOKASSA_SECRET_KEY", "")
    results = []
    for firm in store.firms():
        # The commercial individual-account model is manual SBP only. Skip
        # before reserving, retrying or contacting the provider, even if an
        # old consent, payment method or pending reservation remains.
        if store.is_personal_firm(firm["id"]):
            if firm.get("auto_renew"):
                results.append({"firm_id": firm["id"], "status": "manual_renewal_required", "skipped": True})
            continue
        if (firm.get("status") != "active" or not firm.get("auto_renew") or not firm.get("saved_payment_method_id")
                or store.payment_review_pending(firm["id"])):
            continue
        period = Storage._parse(firm.get("paid_until"))
        if not period or period > moment + timedelta(days=int(days)):
            continue
        if not new_payment_creation_allowed():
            results.append({"firm_id": firm["id"], "status": "fiscal_policy_required"})
            continue
        period_end = firm["paid_until"]
        existing = store.renew_payment(firm["id"], period_end)
        if existing and existing["status"] in ("creating", "pending", "succeeded"):
            results.append({
                "firm_id": firm["id"], "status": "pending" if existing["status"] == "creating"
                else existing["status"], "payment_id": existing.get("payment_id"), "skipped": True,
            })
            continue
        fail_count = int(firm.get("renew_fail_count") or 0)
        if fail_count >= MAX_RENEW_FAILURES:
            results.append({"firm_id": firm["id"], "status": "stopped", "fail_count": fail_count})
            continue
        last_attempt = Storage._parse(firm.get("last_renew_attempt"))
        if fail_count and last_attempt:
            retry_at = last_attempt + _retry_delay(fail_count)
            if moment < retry_at:
                results.append({
                    "firm_id": firm["id"], "status": "retry_wait", "fail_count": fail_count,
                    "retry_at": _iso(retry_at),
                })
                continue
        if not shop_id or not secret_key:
            results.append({"firm_id": firm["id"], "status": "configuration_error"})
            continue
        try:
            price, period_days = _price_and_period(firm)
        except (InvalidOperation, TypeError, ValueError) as exc:
            count = store.record_renew_failure(firm["id"], f"Некорректный тариф: {exc}", moment)
            results.append({"firm_id": firm["id"], "status": "failed", "fail_count": count})
            continue

        method_fingerprint = hashlib.sha256(firm["saved_payment_method_id"].encode("utf-8")).hexdigest()
        terms = (price, period_days, method_fingerprint)
        if existing and existing.get("idempotence_key"):
            key = existing["idempotence_key"]
        else:
            key = renew_idempotence_key(firm["id"], period_end)
        if (existing and existing.get("payment_id")
                and str(firm.get("last_renew_error") or "").startswith("Автоплатёж отклонён ЮKassa")):
            # Повторять canceled с прежним ключом бессмысленно: ЮKassa вернёт тот же отказ.
            key = renew_idempotence_key(firm["id"], period_end, fail_count + 1)
        if not store.begin_renew_payment(firm["id"], period_end, key, moment, terms=terms):
            # Другой worker занял период между чтением и атомарным началом операции.
            results.append({"firm_id": firm["id"], "status": "pending", "skipped": True})
            continue
        payment_id = None

        def failed(message):
            completed = store.payment_order(key)
            if completed and completed["provider"] == "yookassa" and completed["credited_until"]:
                return {"firm_id": firm["id"], "status": "succeeded", "paid_until": completed["credited_until"]}
            store.finish_renew_payment(firm["id"], period_end, "failed", payment_id, moment)
            count = store.record_renew_failure(firm["id"], message, moment)
            return {"firm_id": firm["id"], "status": "failed", "fail_count": count, "error": str(message)}

        try:
            order = store.payment_order(key)
            if order:
                if (order["provider"] != "yookassa" or order["firm_id"] != firm["id"]
                        or order["shop_id"] != shop_id or order["mode"] != "renew"):
                    raise ValueError("Заказ автоплатежа не соответствует подписке.")
                # ЮKassa дедуплицирует POST только 24 часа. После 23h не
                # повторять неопределённое списание: нужна сверка оператором.
                # https://yookassa.ru/developers/using-api/interaction-format
                if moment - Storage._parse(order["created_at"]) >= timedelta(hours=23):
                    raise ValueError("Истёк безопасный срок повтора; требуется сверка платежа.")
                if (order["method_fingerprint"] != method_fingerprint or order["amount"] != price
                        or order["period_days"] != period_days):
                    raise ValueError("Условия заказа изменились; требуется сверка платежа.")
            else:
                order = store.create_payment_order(key, firm["id"], shop_id, price, period_days, mode="renew",
                                                   method_fingerprint=method_fingerprint, now=moment)
            payment_data = {
                "amount": {"value": order["amount"], "currency": order["currency"]},
                "payment_method_id": firm["saved_payment_method_id"],
                "capture": True,
                "description": f"CourtMonitor: автопродление {firm['name']} ({order['period_days']} дн.)",
                "metadata": {"firm_id": str(order["firm_id"]), "order_id": key},
            }
            # Recheck after claim/order creation, immediately before external
            # call. Cancellation before this point prevents dispatch. A request
            # already submitted may finish and is reconciled, not reissued.
            if not store.renew_admission_valid(firm["id"], period_end, *terms, moment, key):
                store.finish_renew_payment(firm["id"], period_end, "failed", order["provider_payment_id"], moment)
                results.append({"firm_id": firm["id"], "status": "authorization_changed"})
                continue
            payment = create(payment_data, shop_id, secret_key, key)
            if not isinstance(payment, dict):
                raise ValueError("API ЮKassa вернул некорректный ответ")
            status = payment.get("status")
            order = store.observe_order_payment(key, shop_id, payment)
            payment_id = order["provider_payment_id"]
        except (YooKassaFetchError, requests.RequestException, TypeError, ValueError, OverflowError) as exc:
            results.append(failed(f"Ошибка создания автоплатежа: {exc}"))
            continue

        if order["refunded_amount"] != "0.00":
            results.append(failed("Автоплатёж возвращён, требуется сверка."))
            continue
        if status == "canceled":
            details = payment.get("cancellation_details")
            reason = details.get("reason") if isinstance(details, dict) else None
            results.append(failed(f"Автоплатёж отклонён ЮKassa: {reason or 'canceled'}"))
            continue
        if status != "succeeded" and not order["credited_until"]:
            if not payment_id:
                results.append(failed("API ЮKassa не вернул id ожидающего платежа"))
                continue
            # Не продлеваем и не создаём повторно: succeeded придёт через webhook.
            store.finish_renew_payment(firm["id"], period_end, "pending", payment_id, moment)
            results.append({"firm_id": firm["id"], "status": "pending", "payment_id": payment_id})
            continue
        new_until = order["credited_until"]
        store.finish_renew_payment(firm["id"], period_end, "succeeded", str(payment_id), moment)
        results.append({
            "firm_id": firm["id"], "status": "succeeded", "payment_id": str(payment_id),
            "paid_until": new_until,
        })
    return results


def _days_word(number):
    if number % 10 == 1 and number % 100 != 11:
        return "день"
    if 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
        return "дня"
    return "дней"


def pending_notifications(store, now=None):
    """Вернуть JSON-совместимые события для канала доставки владельцу/фирме.

    Функция не отправляет и не помечает события доставленными. Канал должен сохранять ``event_id`` отправленных
    событий: он стабилен для каждого срока, конкретной неудачи и конкретного отказа пользователя, поэтому повторный
    проход не приведёт к дублированию сообщений. Окончание формируется в календарные даты за 7 и 3 дня.
    """
    moment = _utc(now)
    events = []
    for firm in store.firms():
        paid_until = Storage._parse(firm.get("paid_until"))
        if paid_until:
            days_left = (paid_until.date() - moment.date()).days
            if days_left in (7, 3):
                events.append({
                    "event_id": f"expiring:{firm['id']}:{firm['paid_until']}:{days_left}",
                    "type": "subscription_expiring",
                    "recipients": ["owner", "firm"],
                    "firm_id": firm["id"], "firm_name": firm["name"],
                    "days_left": days_left, "paid_until": firm["paid_until"],
                    "message": f"Подписка заканчивается через {days_left} {_days_word(days_left)}.",
                })
        if firm.get("last_renew_error") and firm.get("last_renew_attempt"):
            events.append({
                "event_id": f"renew-failed:{firm['id']}:{firm['last_renew_attempt']}",
                "type": "renew_failed",
                "recipients": ["owner", "firm"],
                "firm_id": firm["id"], "firm_name": firm["name"],
                "fail_count": int(firm.get("renew_fail_count") or 0),
                "attempted_at": firm["last_renew_attempt"], "error": firm["last_renew_error"],
                "message": "Автосписание не удалось.",
            })
        if not firm.get("auto_renew") and firm.get("auto_renew_disabled_at"):
            events.append({
                "event_id": f"auto-renew-disabled:{firm['id']}:{firm['auto_renew_disabled_at']}",
                "type": "auto_renew_disabled",
                "recipients": ["owner"],
                "firm_id": firm["id"], "firm_name": firm["name"],
                "disabled_at": firm["auto_renew_disabled_at"],
                "message": "Автопродление отключено пользователем.",
            })
    return events
