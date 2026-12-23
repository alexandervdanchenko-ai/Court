"""Hosted checkout for authenticated personal accounts.

The browser supplies only an idempotency ID and explicit payment-method consent.
No payment secrets, raw license keys, firm IDs or provider credentials leave the server.
"""
import os
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests
from flask import jsonify, request

from .storage import Storage, CheckoutRateLimit
from .reconciliation import reconcile_known_order
from .yookassa import YooKassaFetchError


def _https_url(value):
    if not isinstance(value, str) or not value or any(ord(c) < 33 for c in value) or "\\" in value:
        raise ValueError("Invalid HTTPS URL")
    u = urlsplit(value)
    if u.scheme != "https" or not u.hostname or u.username or u.password or u.fragment:
        raise ValueError("Invalid HTTPS URL")
    if u.port not in (None, 443):
        raise ValueError("Invalid HTTPS port")
    return u


def register_personal_checkout(app, service, payment_details):
    def account():
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer ") or len(header) > 100:
            return None
        return service.session(header[7:])

    def fail(message, code):
        return jsonify({"error": message}), code

    @app.post("/api/account/checkout")
    def personal_checkout():
        owner = account()
        if not owner:
            return fail("Требуется вход.", 401)
        request.max_content_length = 4096
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) - {"order_id", "save_payment_method"}:
            return fail("Некорректный запрос заказа.", 400)
        save_method = data.get("save_payment_method", False)
        if type(save_method) is not bool:
            return fail("Некорректное согласие на сохранение способа оплаты.", 400)
        try:
            order_id = str(uuid.UUID(data.get("order_id")))
            if order_id != data.get("order_id") or uuid.UUID(order_id).version != 4:
                raise ValueError()
        except (ValueError, TypeError, AttributeError):
            return fail("Некорректный номер заказа.", 400)
        st = service.st
        firm = st.firm(owner["firm_id"])
        shop_id = os.environ.get("YOOKASSA_SHOP_ID", "")
        secret = os.environ.get("YOOKASSA_SECRET_KEY", "")
        base = app.config["PUBLIC_BASE_URL"]
        try:
            u = _https_url(base)
            if u.query or u.path not in ("", "/"):
                raise ValueError()
        except ValueError:
            return fail("Оплата временно недоступна.", 503)
        if not shop_id or not secret:
            return fail("Оплата временно недоступна.", 503)
        try:
            order = st.payment_order(order_id)
            if order:
                if order["firm_id"] != owner["firm_id"] or order["shop_id"] != shop_id or order["mode"] != "manual":
                    return fail("Заказ недоступен.", 409)
                if bool(order["save_method"]) != save_method:
                    return fail("Условия заказа уже зафиксированы.", 409)
                if order["refunded_amount"] != "0.00" or order["provider_status"] == "canceled":
                    return jsonify(order_view(order))
                if order["credited_until"]:
                    return jsonify({"order_id": order_id, "state": "credited"})
                if datetime.now(timezone.utc).replace(tzinfo=None) - Storage._parse(order["created_at"]) >= timedelta(hours=23):
                    return fail("Требуется сверка прежнего платежа.", 409)
            else:
                details = payment_details(firm)
                if not details["payment_available"]:
                    return fail("Оплата временно недоступна.", 503)
                order = st.create_payment_order(order_id, firm["id"], shop_id, details["price"],
                                                details["period_days"], save_method=save_method, personal_limit=True)
            # Ограничиваем и повторный запрос к провайдеру с тем же заказом.
            if not service._reserve("checkout:account:" + str(owner["id"]), 12):
                return jsonify({"error": "Слишком много попыток. Повторите позже."}), 429, {"Retry-After": "900"}
            payload = {
                "amount": {"value": order["amount"], "currency": order["currency"]},
                "confirmation": {"type": "redirect", "return_url": base + "/account/payment-return"},
                "capture": True,
                "description": "CourtMonitor: личная подписка",
                "metadata": {"firm_id": str(order["firm_id"]), "order_id": order_id},
            }
            if save_method:
                payload["save_payment_method"] = True
            payment = app.config["YOOKASSA_CREATE"](payload, shop_id, secret, order_id)
            order = st.apply_order_payment(order_id, shop_id, payment)
            if order["credited_until"]:
                return jsonify({"order_id": order_id, "state": "credited"})
            confirmation = payment.get("confirmation")
            target = confirmation.get("confirmation_url") if isinstance(confirmation, dict) else None
            if _https_url(target).hostname not in ("yookassa.ru", "yoomoney.ru"):
                raise ValueError("Untrusted checkout host")
        except CheckoutRateLimit:
            return jsonify({"error": "Слишком много новых заказов. Повторите позже."}), 429, {"Retry-After": "3600"}
        except (YooKassaFetchError, requests.RequestException, ValueError, TypeError):
            return fail("Не удалось создать платёж. Повторите с тем же заказом.", 502)
        return jsonify({"order_id": order_id, "state": "pending", "confirmation_url": target})

    @app.get("/api/account/checkout/<order_id>")
    def personal_checkout_status(order_id):
        owner = account()
        if not owner:
            return fail("Требуется вход.", 401)
        order = service.st.payment_order(order_id)
        if not order or order["firm_id"] != owner["firm_id"] or order["mode"] != "manual":
            return fail("Заказ недоступен.", 404)
        return jsonify(order_view(order))

    def order_view(order):
        state = ("refunded" if order["refunded_amount"] != "0.00" else
                 "credited" if order["credited_until"] else
                 "canceled" if order["provider_status"] == "canceled" else "pending")
        return {"order_id": order["order_id"], "state": state, "amount": order["amount"],
                "currency": order["currency"], "period_days": order["period_days"],
                "refunded_amount": order["refunded_amount"]}

    @app.post("/api/account/checkout/<order_id>/reconcile")
    def personal_checkout_reconcile(order_id):
        owner = account()
        if not owner:
            return fail("Требуется вход.", 401)
        order = service.st.payment_order(order_id)
        if not order or order["firm_id"] != owner["firm_id"] or order["mode"] != "manual":
            return fail("Заказ недоступен.", 404)
        if not service._reserve("reconcile:account:" + str(owner["id"]), 6):
            return jsonify({"error": "Слишком много попыток. Повторите позже."}), 429, {"Retry-After": "900"}
        try:
            observed = reconcile_known_order(service.st, order, app.config["YOOKASSA_FETCH"])
        except (YooKassaFetchError, requests.RequestException, ValueError, TypeError):
            return fail("Не удалось сверить платёж. Повторите позже или обратитесь в поддержку.", 502)
        return jsonify(order_view(observed))

    @app.get("/account/payment-return")
    def personal_payment_return():
        # Return from hosted checkout is never proof of payment.
        return ("Вернитесь в личный кабинет CourtMonitor, чтобы проверить статус оплаты.", 200,
                {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"})
