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

from .storage import Storage, CheckoutRateLimit, CheckoutPending
from .web_auth import authenticated_token, bearer_token
from .accounts import AuthError
from .reconciliation import reconcile_known_order
from .yookassa import YooKassaFetchError
from .fiscal_contract import new_payment_creation_allowed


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
    from .synthetic_tariff_cabinet import register_synthetic_tariff_cabinet, fixture_mode, local_confirmation
    register_synthetic_tariff_cabinet(app,service)
    def account():
        return service.session(authenticated_token())

    def fail(message, code):
        return jsonify({"error": message}), code

    @app.post("/api/account/checkout")
    def personal_checkout():
        raw = authenticated_token()
        owner = service.session(raw)
        if not owner:
            return fail("Требуется вход.", 401)
        def still_authorized():
            current=service.session(raw)
            return bool(current and current["id"]==owner["id"] and current["firm_id"]==owner["firm_id"])
        if not new_payment_creation_allowed():
            return fail("Оплата временно недоступна.", 503)
        request.max_content_length = 4096
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) - {"order_id", "save_payment_method"}:
            return fail("Некорректный запрос заказа.", 400)
        save_method = data.get("save_payment_method", False)
        if type(save_method) is not bool:
            return fail("Некорректное согласие на сохранение способа оплаты.", 400)
        if save_method:
            return fail("Продление возможно только вручную через СБП без сохранения способа.", 409)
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
            from .versioned_tariff import current_effective_version, snapshot as tariff_snapshot
            if order:
                if (order["provider"] != "yookassa" or order["firm_id"] != owner["firm_id"]
                        or order["shop_id"] != shop_id or order["mode"] != "manual"):
                    return fail("Заказ недоступен.", 409)
                # A fixture versioned order must never dispatch a provider POST.
                if tariff_snapshot(st.conn,order_id) is not None:
                    return fail("Новый тариф требует отдельного подтверждения.", 409)
                if order["save_method"] or order["method_fingerprint"]:
                    return fail("Прежний заказ требует сверки, повтор оплаты недоступен.", 409)
                if order["refunded_amount"] != "0.00" or order["provider_status"] == "canceled":
                    return jsonify(order_view(order))
                if order["credited_until"]:
                    return jsonify({"order_id": order_id, "state": "credited"})
                if datetime.now(timezone.utc).replace(tzinfo=None) - Storage._parse(order["created_at"]) >= timedelta(hours=23):
                    return fail("Требуется сверка прежнего платежа.", 409)
            else:
                moment = datetime.fromtimestamp(service.now(), timezone.utc).replace(tzinfo=None)
                if current_effective_version(st.conn,moment.strftime("%Y-%m-%d %H:%M:%S")) is not None:
                    return fail("Новый тариф требует отдельного подтверждения. Новая оплата пока недоступна.", 409)
                details = payment_details(firm)
                if not details["payment_available"]:
                    return fail("Оплата временно недоступна.", 503)
                order = st.create_payment_order(order_id, firm["id"], shop_id, details["price"],
                                                details["period_days"], save_method=save_method, personal_limit=True, now=moment,
                                                browser_single_pending="Authorization" not in request.headers,
                                                authorize=still_authorized)
            # Ограничиваем и повторный запрос к провайдеру с тем же заказом.
            if not service._reserve("checkout:account:" + str(owner["id"]), 12):
                return jsonify({"error": "Слишком много попыток. Повторите позже."}), 429, {"Retry-After": "900"}
            payload = {
                "amount": {"value": order["amount"], "currency": order["currency"]},
                "confirmation": {"type": "redirect", "return_url": base + "/account/payment-return"},
                "payment_method_data": {"type": "sbp"},
                "capture": True,
                "description": "CourtMonitor: личная подписка",
                "metadata": {"firm_id": str(order["firm_id"]), "order_id": order_id},
            }
            if not still_authorized():
                return fail("Требуется вход.", 401)
            if not st.personal_entitlement(owner["firm_id"], datetime.fromtimestamp(service.now(), timezone.utc).replace(tzinfo=None))["trial_payment_allowed"]:
                return fail("Регистрационный срок бесплатного периода не подтверждён.", 409)
            payment = app.config["YOOKASSA_CREATE"](payload, shop_id, secret, order_id)
            order = st.apply_order_payment(order_id, shop_id, payment)
            if order["credited_until"]:
                return jsonify({"order_id": order_id, "state": "credited"})
            confirmation = payment.get("confirmation")
            target = confirmation.get("confirmation_url") if isinstance(confirmation, dict) else None
            if _https_url(target).hostname not in ("yookassa.ru", "yoomoney.ru"):
                raise ValueError("Untrusted checkout host")
        except PermissionError:
            return fail("Требуется вход.", 401)
        except CheckoutPending:
            return fail("Сначала завершите прежний платёж. Обновите кабинет.", 409)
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
        result = {"order_id": order["order_id"], "state": state, "amount": order["amount"],
                "created_at": order["created_at"], "save_payment_method": bool(order["save_method"]), "mode": order["mode"],
                "currency": order["currency"], "period_days": order["period_days"],
                "refunded_amount": order["refunded_amount"]}
        from .versioned_tariff import snapshot as tariff_snapshot
        if (order["save_method"] or order["method_fingerprint"] or order["mode"] != "manual"
                or tariff_snapshot(service.st.conn,order["order_id"]) is not None):
            result["retry_available"] = False
        if fixture_mode(app):
            try:
                result["local_confirmation"]=local_confirmation(service.st,order)
            except ValueError:
                pass
        return result

    @app.get("/api/account/orders")
    def orders():
        owner = account()
        if not owner:
            return fail("Требуется вход.", 401)
        # Always include unresolved manual orders first, even if older than history.
        rows = service.st.conn.execute(
            "SELECT * FROM payment_orders WHERE firm_id=? "
            "ORDER BY CASE WHEN mode='manual' AND credited_until IS NULL AND COALESCE(provider_status,'')!='canceled' "
            "AND refunded_amount='0.00' THEN 0 ELSE 1 END, created_at DESC LIMIT 50",
            (owner["firm_id"],)).fetchall()
        return jsonify({"orders": [order_view(row) for row in rows]})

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

    @app.post("/api/account/desktop/payment-check")
    def desktop_payment_check():
        """Check at most one existing order; never create or charge a payment.

        Desktop credentials are intentionally not web account credentials.
        Bind to the current installation before any provider I/O; after the
        reconciliation, the ordinary signed desktop lease rechecks authority.
        """
        request.max_content_length = 4096
        data = request.get_json(silent=True)
        if not isinstance(data, dict) or set(data) != {"install_id"}:
            return fail("Некорректный запрос.", 400)
        raw, install_id = bearer_token(), data["install_id"]
        try:
            owner = service.desktop_payment_owner(raw, install_id)
        except AuthError:
            return fail("Сессия не авторизована.", 403)
        if owner is None:
            return jsonify({"state": "replaced"}), 403
        if not service._reserve("payment-check:desktop:" + str(owner["account_id"]), 12):
            return jsonify({"error": "Слишком много попыток. Повторите позже."}), 429, {"Retry-After": "900"}
        # Prefer an unresolved manual order, even when it predates the most
        # recent history. No client-supplied firm/order/payment ID is accepted.
        order = service.st.conn.execute(
            "SELECT * FROM payment_orders WHERE firm_id=? AND mode='manual' AND provider='yookassa' "
            "ORDER BY CASE WHEN credited_until IS NULL AND COALESCE(provider_status,'')!='canceled' "
            "AND refunded_amount='0.00' THEN 0 ELSE 1 END, created_at DESC, order_id DESC LIMIT 1",
            (owner["firm_id"],)).fetchone()
        payment_state = "none"
        if order:
            payment_state = order_view(order)["state"]
            if payment_state == "pending" and order["provider_payment_id"]:
                # Share exactly the same per-account provider limit as web reconcile.
                if not service._reserve("reconcile:account:" + str(owner["account_id"]), 6):
                    payment_state = "rate_limited"
                else:
                    try:
                        observed = reconcile_known_order(service.st, order, app.config["YOOKASSA_FETCH"])
                        payment_state = order_view(observed)["state"]
                    except (YooKassaFetchError, requests.RequestException, ValueError, TypeError):
                        payment_state = "error"
        try:
            result = service.desktop_lease(raw, install_id)
        except AuthError:
            return fail("Сессия не авторизована.", 403)
        if result["state"] == "replaced":
            return jsonify(result), 403
        # Return only state, no order, payment ID, account or provider data.
        return jsonify({**result, "payment_state": payment_state})

    @app.get("/account/payment-return")
    def personal_payment_return():
        # Return from hosted checkout is never proof of payment.
        return ('<!doctype html><html lang="ru"><meta charset="utf-8"><title>CourtMonitor</title>'
                '<p>Вернитесь в личный кабинет CourtMonitor, чтобы сверить статус оплаты.</p>'
                '<a href="/account">Открыть личный кабинет</a></html>', 200,
                {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
                 "Referrer-Policy": "no-referrer", "Content-Security-Policy":
                 "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"})
