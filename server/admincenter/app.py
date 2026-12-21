"""Админ-центр (веб-сервис на Flask): активация, проверка лицензии, webhook оплаты, приём диагностики.

Почему Flask, а не FastAPI: клиентская часть проекта написана на стандартной библиотеке (http.server,
синхронно, без асинхронности и без тяжёлых зависимостей). Flask - такой же синхронный минималистичный стиль,
в окружении уже установлен, у него встроенный тестовый клиент (app.test_client()), поэтому сервис можно
полностью проверить локально без развёртывания VPS. FastAPI тянет asyncio, pydantic и httpx (которого в окружении
нет) - это избыточно для четырёх эндпоинтов и не совпадает со стилем проекта.

Безопасность: webhook оплаты принимается только с верной подписью HMAC-SHA256 (общий секрет с платёжным
сервисом). Диагностика дополнительно обезличивается на сервере. Удалённого выполнения команд на компьютере
клиента нет - сервис только выдаёт подписанные лицензии и принимает данные.
"""
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import requests
from flask import Flask, jsonify, request

from . import keys as KEYS
from .storage import Storage, valid_key_format
from .yookassa import YooKassaFetchError, fetch_payment as fetch_yookassa_payment

LICENSE_FORMAT = "courtmon-license/1"
ROLE_FORMAT = "courtmon-role/1"
ROLE_TTL_DAYS = 7  # документ обновляется вместе с лицензией; неделя покрывает временную недоступность сервера


def _utcnow_iso():
    return datetime.now(timezone.utc).replace(tzinfo=None).strftime("%Y-%m-%d %H:%M:%S")


def _tariff(firm):
    try:
        return json.loads(firm.get("tariff") or "{}")
    except (ValueError, TypeError):
        return {}


def _payment_firm(st, data):
    """Найти фирму по платежу: metadata имеет приоритет над firm_id и ключом активации."""
    metadata = data.get("metadata")
    firm_id = metadata.get("firm_id") if isinstance(metadata, dict) else None
    if firm_id in (None, ""):
        firm_id = data.get("firm_id")
    if firm_id in (None, "") and data.get("key"):
        kinfo = st.key_firm((data.get("key") or "").strip())
        firm_id = kinfo["firm_id"] if kinfo else None
    return st.firm(firm_id) if firm_id not in (None, "") else None


def _amount_matches(tariff, amount):
    """Сверить сумму с ценой тарифа как Decimal с точностью до копеек."""
    price = tariff.get("price")
    if price in (None, "") or amount is None:
        return True
    try:
        cent = Decimal("0.01")
        return Decimal(str(amount)).quantize(cent) == Decimal(str(price)).quantize(cent)
    except (InvalidOperation, ValueError):
        return False


def _record_tariff_payment(st, firm, data, provider, ext_id, allow_period_override=False):
    """Проверить платёж по тарифу и только затем продлить подписку."""
    tariff = _tariff(firm)
    if not _amount_matches(tariff, data.get("amount")):
        return None, "Сумма платежа не соответствует тарифу."
    period = tariff.get("period_days")
    if period in (None, "") and allow_period_override:
        period = data.get("period_days")
    if period in (None, ""):
        period = 30
    try:
        period = int(period)
        if period <= 0:
            raise ValueError
    except (TypeError, ValueError):
        return None, "Некорректный период продления."
    new_until = st.record_payment(firm["id"], provider, str(ext_id or ""), data.get("amount", ""), period)
    return new_until, None


def build_license(firm, install_id):
    """Собрать полезную часть лицензии для подписи."""
    return {
        "format": LICENSE_FORMAT,
        "firm": firm["name"],
        "firm_id": firm["id"],
        "install_id": install_id,
        "tariff": _tariff(firm),
        "paid_until": firm.get("paid_until") or "",
        "status": firm.get("status") or "active",
        "lock_mode": firm.get("lock_mode") if firm.get("lock_mode") in ("soft", "hard") else "soft",
        "issued_at": _utcnow_iso(),
        "nonce": os.urandom(8).hex(),
    }


def build_role(roles):
    """Собрать подписываемый документ назначенных ролей фирмы."""
    issued = datetime.now(timezone.utc).replace(tzinfo=None)
    return {
        "format": ROLE_FORMAT,
        "firm_id": roles["firm_id"],
        "primary": roles["primary"],
        "backup": list(roles.get("backup") or []),
        "issued_at": issued.strftime("%Y-%m-%d %H:%M:%S"),
        "nonce": os.urandom(8).hex(),
        "expires": (issued + timedelta(days=ROLE_TTL_DAYS)).strftime("%Y-%m-%d %H:%M:%S"),
    }


def _license_response(st, firm, install_id):
    """Лицензия и, только после назначения администратором, подписанный документ роли."""
    out = {"license": KEYS.sign_license(build_license(firm, install_id))}
    roles = st.get_roles(firm["id"])
    if roles:
        out["role"] = KEYS.sign_document(build_role(roles))
    return out


# диагностика: убрать с сервера всё, что похоже на персональные данные (защита «в глубину»)
_DIAG_PATTERNS = [
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<почта>"),
    (re.compile(r"\+?\d[\d\s()-]{9,}\d"), "<телефон>"),
    (re.compile(r"\b\d{10,12}\b"), "<число>"),
    (re.compile(r"(bot)?\d{6,}:[A-Za-z0-9_-]{20,}"), "<токен>"),
]


def _sanitize(text, limit):
    t = str(text or "")
    for rx, repl in _DIAG_PATTERNS:
        t = rx.sub(repl, t)
    return t[:limit]


def create_app(db_path="admincenter.db", webhook_secret=None, yookassa_fetch=None):
    app = Flask(__name__)
    app.config["STORE"] = Storage(db_path)
    app.config["WEBHOOK_SECRET"] = (webhook_secret if webhook_secret is not None
                                    else os.environ.get("WEBHOOK_SECRET", "")).encode("utf-8")
    app.config["YOOKASSA_FETCH"] = (yookassa_fetch if yookassa_fetch is not None
                                    else fetch_yookassa_payment)

    def store():
        return app.config["STORE"]

    @app.get("/api/health")
    def health():
        return jsonify({"ok": True, "format": LICENSE_FORMAT})

    @app.get("/api/pubkey")
    def pubkey():
        """Открытый ключ сервера (для справки; в клиент он уже встроен)."""
        return app.response_class(KEYS.public_pem(), mimetype="application/x-pem-file")

    @app.post("/api/activate")
    def activate():
        data = request.get_json(silent=True) or {}
        key = (data.get("key") or "").strip()
        install_id = (data.get("install_id") or "").strip()
        machine_info = _sanitize(data.get("machine_info"), 300)
        if not valid_key_format(key):
            return jsonify({"error": "Ключ активации должен содержать не менее 50 символов разного регистра."}), 400
        if not install_id:
            return jsonify({"error": "Не указан идентификатор установки."}), 400
        st = store()
        kinfo = st.key_firm(key)
        if not kinfo:
            return jsonify({"error": "Ключ активации не найден или отозван."}), 403
        firm = st.firm(kinfo["firm_id"])
        if not firm or firm["status"] != "active":
            return jsonify({"error": "Подписка фирмы не активна."}), 403
        tariff = _tariff(firm)
        seats = int(tariff.get("seats", 1) or 1)
        # ограничение рабочих мест: новую установку принимаем, пока не исчерпан тариф (уже привязанную - всегда)
        if not st.installation(install_id) and st.seats_used(firm["id"]) >= seats:
            return jsonify({"error": f"Исчерпано число рабочих мест по тарифу ({seats})."}), 403
        st.bind_installation(install_id, firm["id"], key, machine_info)
        return jsonify(_license_response(st, firm, install_id))

    @app.post("/api/license")
    def license_check():
        data = request.get_json(silent=True) or {}
        key = (data.get("key") or "").strip()
        install_id = (data.get("install_id") or "").strip()
        st = store()
        inst = st.installation(install_id)
        if not inst:
            return jsonify({"error": "Установка не активирована."}), 403
        kinfo = st.key_firm(key)
        if not kinfo or kinfo["firm_id"] != inst["firm_id"]:
            return jsonify({"error": "Ключ не соответствует установке."}), 403
        firm = st.firm(inst["firm_id"])
        if not firm:
            return jsonify({"error": "Фирма не найдена."}), 404
        st.touch_installation(install_id)
        return jsonify(_license_response(st, firm, install_id))

    @app.post("/api/webhook/payment")
    def webhook_payment():
        raw = request.get_data()
        secret = app.config["WEBHOOK_SECRET"]
        sig = request.headers.get("X-Signature", "")
        expected = hmac.new(secret, raw, hashlib.sha256).hexdigest()
        if not secret or not hmac.compare_digest(sig, expected):
            return jsonify({"error": "Неверная подпись webhook."}), 403
        data = request.get_json(silent=True) or {}
        st = store()
        firm = _payment_firm(st, data)
        if not firm:
            return jsonify({"error": "Фирма не найдена."}), 404
        new_until, error = _record_tariff_payment(
            st, firm, data, data.get("provider", "unknown"), data.get("ext_id", ""),
            allow_period_override=True)
        if error:
            return jsonify({"error": error}), 400
        return jsonify({"ok": True, "paid_until": new_until})

    @app.post("/api/webhook/yookassa")
    def webhook_yookassa():
        data = request.get_json(silent=True) or {}
        if data.get("event") != "payment.succeeded":
            return jsonify({"ok": True, "ignored": data.get("event") or "Событие не задано."})
        shop_id = os.environ.get("YOOKASSA_SHOP_ID", "")
        secret_key = os.environ.get("YOOKASSA_SECRET_KEY", "")
        if not shop_id or not secret_key:
            return jsonify({"error": "Не настроены YOOKASSA_SHOP_ID и YOOKASSA_SECRET_KEY."}), 503
        obj = data.get("object")
        payment_id = obj.get("id") if isinstance(obj, dict) else None
        if not payment_id:
            return jsonify({"error": "В уведомлении не указан id платежа."}), 400
        try:
            payment = app.config["YOOKASSA_FETCH"](str(payment_id), shop_id, secret_key)
        except (YooKassaFetchError, requests.RequestException, ValueError):
            return jsonify({"error": "Не удалось проверить платёж через API ЮKassa."}), 502
        if not isinstance(payment, dict):
            return jsonify({"error": "API ЮKassa вернул некорректный платёж."}), 502
        if payment.get("status") != "succeeded":
            return jsonify({"ok": True, "ignored": f"Статус платежа: {payment.get('status') or 'не задан'}."})
        amount = payment.get("amount")
        if not isinstance(amount, dict) or amount.get("value") in (None, ""):
            return jsonify({"error": "API ЮKassa вернул платёж без суммы."}), 502
        # Продлеваем только по данным, полученным повторным запросом к API, а не из тела webhook.
        payment_data = {"metadata": payment.get("metadata"), "amount": amount["value"]}
        st = store()
        firm = _payment_firm(st, payment_data)
        if not firm:
            return jsonify({"error": "Фирма не найдена."}), 404
        new_until, error = _record_tariff_payment(
            st, firm, payment_data, "yookassa", payment.get("id") or payment_id)
        if error:
            return jsonify({"error": error}), 400
        return jsonify({"ok": True, "paid_until": new_until})

    @app.post("/api/diag")
    def diag():
        data = request.get_json(silent=True) or {}
        install_id = (data.get("install_id") or "").strip()
        st = store()
        inst = st.installation(install_id) if install_id else None
        firm_id = inst["firm_id"] if inst else None
        if not firm_id and data.get("key"):
            kinfo = st.key_firm((data.get("key") or "").strip())
            firm_id = kinfo["firm_id"] if kinfo else None
        st.add_diag(firm_id, install_id, _sanitize(data.get("app_version"), 50),
                    _sanitize(data.get("kind"), 200), _sanitize(data.get("message"), 8000))
        return jsonify({"ok": True})

    return app
