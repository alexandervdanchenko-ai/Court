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
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

import requests
from flask import Flask, abort, jsonify, redirect, render_template_string, request, url_for

from . import keys as KEYS
from .storage import Storage, valid_key_format
from .yookassa import (
    YooKassaFetchError,
    create_payment as create_yookassa_payment,
    fetch_payment as fetch_yookassa_payment,
)

LICENSE_FORMAT = "courtmon-license/1"
ROLE_FORMAT = "courtmon-role/1"
ROLE_TTL_DAYS = 7  # документ обновляется вместе с лицензией; неделя покрывает временную недоступность сервера

_PAY_PAGE_TEMPLATE = """<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Оплата подписки CourtMonitor</title>
  <style>
    body { margin: 0; background: #f4f6f8; color: #20252b; font: 16px/1.5 Arial, sans-serif; }
    main { max-width: 560px; margin: 48px auto; padding: 28px; background: white; border-radius: 12px;
           box-shadow: 0 3px 18px #0001; }
    h1 { margin-top: 0; font-size: 26px; } .firm { font-size: 20px; font-weight: bold; }
    dt { color: #626b75; } dd { margin: 2px 0 14px; font-weight: bold; }
    button { padding: 12px 24px; border: 0; border-radius: 7px; background: #1769aa; color: white;
             font-size: 17px; cursor: pointer; }
    button.secondary { background: #626b75; } form { margin: 12px 0; } label { display: block; margin: 12px 0; }
    .error { padding: 12px; background: #fff0f0; color: #9d1c1c; border-radius: 6px; }
    .note { margin-top: 24px; color: #626b75; font-size: 14px; }
  </style>
</head>
<body><main>
  <h1>Оплата подписки CourtMonitor</h1>
  <p class="firm">{{ firm_name }}</p>
  {% if error %}<p class="error" role="alert">{{ error }}</p>{% endif %}
  <dl>
    <dt>Период подписки</dt><dd>{{ period_days }} дн.</dd>
    <dt>Стоимость</dt><dd>{% if payment_available %}{{ price }} ₽{% else %}не задана{% endif %}</dd>
    <dt>Рабочих мест</dt><dd>{{ seats }}</dd>
    <dt>Оплачено до</dt><dd>{{ paid_until }} (UTC)</dd>
  </dl>
  {% if auto_renew %}
  <p>Автопродление включено, следующее списание не позднее {{ next_renew_date }}.</p>
  <form method="post" action="{{ url_for('pay_autorenew', token=token, action='off') }}">
    <button class="secondary" type="submit">Отключить автопродление</button>
  </form>
  {% else %}
  <p>Автопродление отключено.</p>
  <p>Автосписания выполняются по сохранённому способу оплаты. Отключить автопродление можно в любой момент
  на этой же странице.</p>
  {% if has_saved_payment_method %}
  <form method="post" action="{{ url_for('pay_autorenew', token=token, action='on') }}">
    <button type="submit">Включить автопродление</button>
  </form>
  {% else %}
  <p>Сначала оплатите с сохранением способа оплаты.</p>
  {% endif %}
  {% endif %}
  {% if payment_available %}
  <form method="post" action="{{ url_for('pay_create', token=token) }}">
    {% if auto_renew %}
    <p>Способ оплаты будет сохранён для автопродления.</p>
    {% else %}
    <label><input type="checkbox" name="save_payment_method" value="1">
      Сохранить способ оплаты для автопродления</label>
    {% endif %}
    <button type="submit">Оплатить</button>
  </form>
  {% else %}
  <p>Свяжитесь с разработчиком, чтобы настроить стоимость подписки.</p>
  {% endif %}
  <p class="note">После оплаты вы вернётесь на эту страницу. Если оплата прошла, а срок не изменился —
  подождите минуту и обновите страницу.</p>
</main></body>
</html>"""


def _payment_details(firm):
    """Подготовить только публичные сведения тарифа и проверить возможность оплаты."""
    tariff = _tariff(firm)
    try:
        period_days = int(tariff.get("period_days", 30))
        period_valid = period_days > 0
    except (TypeError, ValueError):
        period_days, period_valid = tariff.get("period_days") or "не задан", False
    try:
        seats = int(tariff.get("seats", 1) or 1)
        seats_valid = seats > 0
    except (TypeError, ValueError):
        seats, seats_valid = tariff.get("seats") or "не задано", False
    price = None
    if tariff.get("price") not in (None, ""):
        try:
            amount = Decimal(str(tariff["price"])).quantize(Decimal("0.01"))
            if not amount.is_finite() or amount <= 0:
                raise ValueError
            price = f"{amount:.2f}"
        except (InvalidOperation, TypeError, ValueError):
            price = None
    available = bool(price and period_valid and seats_valid)
    return {
        "firm_name": firm["name"],
        "period_days": period_days,
        "seats": seats,
        "price": price if available else None,
        "paid_until": firm.get("paid_until") or "не указан",
        "payment_available": available,
        "auto_renew": bool(firm.get("auto_renew")),
        "has_saved_payment_method": bool(firm.get("saved_payment_method_id")),
        "next_renew_date": (firm.get("paid_until") or "")[:10] or "не определена",
    }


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
    payload = {
        "format": ROLE_FORMAT,
        "firm_id": roles["firm_id"],
        "primary": roles["primary"],
        "backup": list(roles.get("backup") or []),
        "issued_at": issued.strftime("%Y-%m-%d %H:%M:%S"),
        # Nonce стабилен для неизменного назначения: иначе независимые /api/license телефона
        # и worker никогда не дадут heartbeat с одинаковым nonce. Смена любой роли его меняет.
        "nonce": hashlib.sha256(KEYS.canonical({
            "firm_id": roles["firm_id"], "primary": roles["primary"],
            "backup": list(roles.get("backup") or []), "worker": roles.get("worker"),
        })).hexdigest()[:32],
        "expires": (issued + timedelta(days=ROLE_TTL_DAYS)).strftime("%Y-%m-%d %H:%M:%S"),
    }
    # Необязательное поле сохраняет формат courtmon-role/1 и совместимость старых документов.
    if roles.get("worker"):
        payload["worker"] = roles["worker"]
    return payload


def _license_response(st, firm, install_id):
    """Лицензия и, только после назначения администратором, подписанный документ роли."""
    out = {"license": KEYS.sign_license(build_license(firm, install_id))}
    roles = st.get_roles(firm["id"])
    if roles:
        out["role"] = KEYS.sign_document(build_role(roles))
    return out


# диагностика: убрать с сервера всё, что похоже на персональные данные (защита «в глубину»)
_DIAG_PATTERNS = [
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), "<токен>"),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*"), "<токен>"),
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


def create_app(db_path="admincenter.db", webhook_secret=None, yookassa_fetch=None,
               yookassa_create=None, public_base_url=None):
    app = Flask(__name__)
    app.config["STORE"] = Storage(db_path)
    app.config["WEBHOOK_SECRET"] = (webhook_secret if webhook_secret is not None
                                    else os.environ.get("WEBHOOK_SECRET", "")).encode("utf-8")
    app.config["YOOKASSA_FETCH"] = (yookassa_fetch if yookassa_fetch is not None
                                    else fetch_yookassa_payment)
    app.config["YOOKASSA_CREATE"] = (yookassa_create if yookassa_create is not None
                                     else create_yookassa_payment)
    app.config["PUBLIC_BASE_URL"] = (public_base_url if public_base_url is not None
                                     else os.environ.get("PUBLIC_BASE_URL", "")).rstrip("/")

    def store():
        return app.config["STORE"]

    def render_pay_page(firm, token, error=None):
        return render_template_string(
            _PAY_PAGE_TEMPLATE, token=token, error=error, **_payment_details(firm))

    def pay_page_url(token):
        base = app.config["PUBLIC_BASE_URL"]
        return f"{base}/pay/{token}" if base else url_for("pay_page", token=token, _external=True)

    @app.get("/pay/<token>")
    def pay_page(token):
        firm = store().firm_by_pay_token(token)
        if not firm:
            abort(404)
        return render_pay_page(firm, token)

    @app.post("/pay/<token>/autorenew/<action>")
    def pay_autorenew(token, action):
        if action not in ("on", "off"):
            abort(404)
        st = store()
        firm = st.firm_by_pay_token(token)
        if not firm:
            abort(404)
        if action == "off":
            # Электронный отказ принимаем всегда, даже если привязка способа уже потеряна.
            st.set_auto_renew(firm["id"], False, by_user=True)
        else:
            if not firm.get("saved_payment_method_id"):
                return render_pay_page(
                    firm, token, "Сначала оплатите с сохранением способа оплаты.")
            st.set_auto_renew(firm["id"], True, by_user=True)
        return redirect(url_for("pay_page", token=token))

    @app.post("/pay/<token>/create")
    def pay_create(token):
        st = store()
        firm = st.firm_by_pay_token(token)
        if not firm:
            abort(404)
        details = _payment_details(firm)
        if not details["payment_available"]:
            return render_pay_page(firm, token)
        shop_id = os.environ.get("YOOKASSA_SHOP_ID", "")
        secret_key = os.environ.get("YOOKASSA_SECRET_KEY", "")
        if not shop_id or not secret_key:
            return render_pay_page(
                firm, token, "Оплата временно недоступна: сервис не настроен. Свяжитесь с разработчиком.")
        payment_data = {
            "amount": {"value": details["price"], "currency": "RUB"},
            "confirmation": {"type": "redirect", "return_url": pay_page_url(token)},
            "capture": True,
            "description": f"CourtMonitor: подписка {firm['name']} ({details['period_days']} дн.)",
            "metadata": {"firm_id": firm["id"]},
        }
        # Для первой привязки достаточно save_payment_method; payment_method_data не требуется.
        if firm.get("auto_renew") or request.form.get("save_payment_method") == "1":
            payment_data["save_payment_method"] = True
        try:
            payment = app.config["YOOKASSA_CREATE"](
                payment_data, shop_id, secret_key, str(uuid.uuid4()))
            if not isinstance(payment, dict):
                raise ValueError("Некорректный ответ API")
            confirmation = payment.get("confirmation")
            confirmation_url = confirmation.get("confirmation_url") if isinstance(confirmation, dict) else None
            if not isinstance(confirmation_url, str) or not confirmation_url:
                raise ValueError("В ответе API нет confirmation_url")
        except (YooKassaFetchError, requests.RequestException, ValueError):
            return render_pay_page(
                firm, token,
                "Не удалось создать платёж в ЮKassa. Попробуйте ещё раз или свяжитесь с разработчиком.")
        # Срок меняет только проверенный webhook после фактической оплаты, а не создание платежа.
        return redirect(confirmation_url)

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
        payment_method = payment.get("payment_method")
        method_id = None
        if (isinstance(payment_method, dict) and payment_method.get("saved") is True
                and payment_method.get("id")):
            method_id = str(payment_method["id"])
        st.payment_succeeded(firm["id"], method_id)
        st.mark_renew_payment_succeeded(payment.get("id") or payment_id)
        return jsonify({"ok": True, "paid_until": new_until})

    @app.post("/api/diag")
    def diag():
        # Лимит только этого маршрута: достаточен для существующего отчёта
        # в 8000 символов в UTF-8/JSON, не затрагивает платежи и синхронизацию.
        request.max_content_length = 128 * 1024
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify({"error": "Некорректный отчёт."}), 400
        install_id, key = data.get("install_id"), data.get("key")
        if (not isinstance(install_id, str) or not isinstance(key, str)
                or not install_id.strip() or len(install_id) > 256 or len(key) > 256
                or not valid_key_format(key)):
            return jsonify({"error": "Отчёт не авторизован."}), 403
        install_id, key = install_id.strip(), key.strip()
        fields = {}
        for name, limit in (("app_version", 50), ("kind", 200), ("message", 8000)):
            value = data.get(name, "")
            if not isinstance(value, str):
                return jsonify({"error": "Некорректный отчёт."}), 400
            # В дополнение к шаблонам удаляем сам ключ аутентификации, если
            # он случайно оказался в свободном тексте.
            fields[name] = _sanitize(value.replace(key, "<ключ скрыт>"), limit)
        if not store().add_bound_diag(install_id, key, fields["app_version"],
                                      fields["kind"], fields["message"]):
            return jsonify({"error": "Отчёт не авторизован."}), 403
        return jsonify({"ok": True})

    # интернет-ретранслятор зашифрованных снимков/журналов узлов (К3, docs/sync-channels.md)
    from .relay import register_relay
    register_relay(app, app.config["STORE"])

    return app
