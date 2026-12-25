"""Dedicated isolated browser fixture bridge; no routable payment provider.

A reference is a local preview identifier, never QR, redirect or payment
proof. A historical provider confirmation URL was not stored by the
canonical order schema and must not be reconstructed.
"""
import os
from html import escape
from urllib.parse import urlsplit
from flask import abort, jsonify, request
from .versioned_checkout_consent import SyntheticCheckoutConsent, enabled, is_consented, _uuid
from .versioned_tariff import snapshot as tariff_snapshot
from .web_auth import authenticated_token, browser_token, trusted_origin

FLAG="SYNTHETIC_TARIFF_CABINET_REGISTERED"


def _invalid_origin(base):
    try:
        p=urlsplit(base)
        return bool(p.scheme=="https" and p.hostname and p.hostname.endswith(".invalid")
                    and not p.username and not p.password and p.port in (None,443)
                    and p.path in ("","/") and not p.query and not p.fragment)
    except (ValueError,TypeError):
        return False


def fixture_mode(app):
    return app.config.get(FLAG) is True


def available(app,account):
    return fixture_mode(app) and enabled() and bool(account and account["email"].endswith("@example.invalid"))


def local_confirmation(store,order):
    """Pure local fake-provider presentation, not an external confirmation."""
    order_id=_uuid(order["order_id"])
    if order["mode"]!="manual" or order["currency"]!="RUB":
        raise ValueError("unavailable fixture order")
    consented=is_consented(store.conn,order_id)
    if not consented and tariff_snapshot(store.conn,order_id) is not None:
        raise ValueError("unrelated synthetic order")
    return {"kind":"synthetic-order" if consented else "historical-order",
            "reference":order_id,"amount":order["amount"],"currency":order["currency"],
            "period_days":order["period_days"],"can_pay":False,
            "confirmation_url":None}


def register_synthetic_tariff_cabinet(app,service):
    # Register only at explicitly isolated startup. Turning flag on in a
    # running default app never installs these routes. Turning it off disables
    # them immediately but does not permit provider access in a fixture app.
    app.config[FLAG]=False
    if not enabled():
        return
    if (not _invalid_origin(app.config["PUBLIC_BASE_URL"]) or service.st._existing_identity is not None
            or any(os.environ.get(k) for k in ("YOOKASSA_SECRET_KEY","YOOKASSA_SHOP_ID","WEBHOOK_SECRET"))
            or any(v for k, v in os.environ.items() if k.startswith("TOCHKA_"))
            or app.config.get("WEBHOOK_SECRET")):
        raise RuntimeError("Synthetic cabinet requires isolated invalid origin and no provider credentials")
    app.config[FLAG]=True
    def no_provider(*_args,**_kwargs):
        raise ValueError("Provider disabled in synthetic cabinet")
    app.config["YOOKASSA_CREATE"]=no_provider
    app.config["YOOKASSA_FETCH"]=no_provider

    @app.before_request
    def synthetic_provider_boundary():
        # Block actual payment endpoints *before* legacy order creation or
        # generic callback credit. Callback replacement is a second barrier.
        if request.endpoint in {"personal_checkout","personal_checkout_reconcile","desktop_payment_check",
                                "pay_create","pay_autorenew","webhook_payment","webhook_yookassa"}:
            return jsonify({"error":"Тестовый кабинет: реальные платежи недоступны."}),503
        if request.endpoint=="account_autorenew":
            request.max_content_length=4096
            data=request.get_json(silent=True)
            if not isinstance(data,dict) or data.get("enabled") is not False:
                return jsonify({"error":"Тестовый кабинет: автосписания недоступны."}),503

    def request_owner():
        if not available(app,service.session(browser_token())):
            abort(404)
        if "Authorization" in request.headers or not trusted_origin(app.config["PUBLIC_BASE_URL"]):
            abort(403)
        raw=authenticated_token()
        if not raw or raw!=browser_token():
            abort(403)
        owner=service.session(raw)
        if not available(app,owner):
            abort(403)
        request.max_content_length=4096
        if not request.is_json:
            abort(400)
        data=request.get_json(silent=True)
        if type(data) is not dict:
            abort(400)
        if not service._reserve("synthetic-tariff-checkout:"+str(owner["id"]),24):
            abort(429)
        return raw,owner,data

    @app.post("/api/account/tariff-preview/quote")
    def synthetic_tariff_quote():
        raw,_,data=request_owner()
        if data:
            abort(400)
        try:
            return jsonify(SyntheticCheckoutConsent(service).quote(raw))
        except ValueError:
            return jsonify({"error":"Тестовый тариф пока недоступен."}),409

    @app.post("/api/account/tariff-preview/accept")
    def synthetic_tariff_accept():
        raw,owner,data=request_owner()
        if set(data)!={"order_id","acknowledgement","confirmed"}:
            abort(400)
        try:
            result=SyntheticCheckoutConsent(service).accept(raw,data["order_id"],data["acknowledgement"],confirmed=data["confirmed"])
            order=service.st.payment_order(result["order_id"])
            if not order or order["firm_id"]!=owner["firm_id"]:
                abort(404)
            return jsonify({**result,"local_confirmation":local_confirmation(service.st,order)})
        except ValueError:
            return jsonify({"error":"Тариф изменился, подтверждение истекло или прежний заказ ещё не завершён. Обновите кабинет."}),409

    @app.post("/api/account/tariff-preview/local-order")
    def synthetic_tariff_local_order():
        _,owner,data=request_owner()
        if set(data)!={"order_id"}:
            abort(400)
        try:oid=_uuid(data["order_id"])
        except ValueError:abort(400)
        order=service.st.payment_order(oid)
        if not order or order["firm_id"]!=owner["firm_id"] or order["mode"]!="manual":
            abort(404)
        try:return jsonify(local_confirmation(service.st,order))
        except ValueError:abort(404)

    @app.get("/account/tariff-preview/order/<order_id>")
    def synthetic_checkout_page(order_id):
        # Read-only same-origin stand-in for a hosted SBP page. This route
        # accepts no result, redirect, callback or settlement from the buyer.
        owner=service.session(browser_token())
        if "Authorization" in request.headers or not available(app,owner):
            abort(404)
        try:oid=_uuid(order_id)
        except ValueError:abort(404)
        order=service.st.payment_order(oid)
        if (not order or order["firm_id"]!=owner["firm_id"] or order["mode"]!="manual"
                or order["save_method"] or not is_consented(service.st.conn,oid)):
            abort(404)
        try:ref=local_confirmation(service.st,order)
        except ValueError:abort(404)
        # The synthetic consent trigger prohibits settlement. A return/back
        # navigation must never claim success or cancel the immutable order.
        if order["credited_until"] or order["provider_status"]=="canceled" or order["refunded_amount"]!="0.00":
            abort(409)
        return ("<!doctype html><html lang='ru'><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width, initial-scale=1'>"
                "<title>Тестовая страница СБП | CourtMonitor</title>"
                "<main><h1>Тестовая страница СБП</h1><p>Заказ № " + escape(ref["reference"]) + "</p>"
                "<p>" + escape(ref["amount"]) + " ₽ / " + str(ref["period_days"]) + " дней. "
                "Ожидает подтверждения. Реальная оплата и QR недоступны.</p>"
                "<p>Возврат в кабинет не подтверждает платёж и не отменяет заказ.</p>"
                "<p>Никаких автосписаний. Продление вручную через СБП.</p>"
                "<a href='/account'>Вернуться без оплаты / проверить статус</a></main></html>",200,
                {"Content-Type":"text/html; charset=utf-8","Cache-Control":"no-store",
                 "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff",
                 "X-Frame-Options":"DENY","Content-Security-Policy":
                 "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"})
