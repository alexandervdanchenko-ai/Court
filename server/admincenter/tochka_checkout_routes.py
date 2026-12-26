"""Isolated test-only HTTP boundary for canonical checkout.

Never registered by the application factory or commercial account stage.
No production configuration, migration, payment dispatch, links or credit.
The fixture origin and temporary database location are deliberately fixed.
"""
import json
import sqlite3
from pathlib import Path

from flask import jsonify, request
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge

from . import tochka_checkout_quote as Q
from .web_auth import authenticated_token, browser_token, trusted_origin

FIXTURE_ORIGIN = "https://court.example.invalid"
MAX_JSON = 8192
QUOTE_PATH = "/__fixture__/tochka/quote"
ACCEPT_PATH = "/__fixture__/tochka/accept"

_DISPLAY_FIELDS = frozenset((
    "quote_id", "tariff_version", "amount_minor", "currency", "period_days",
    "terms_version", "terms_sha256", "payment_method", "manual",
    "auto_renew", "effective_at", "expires_at",
))


def _response(value, status=200):
    response = jsonify(value)
    response.status_code = status
    response.headers["Cache-Control"] = "no-store"
    return response


def _error(code, status):
    return _response({"error": code}, status)


def _checkout_error(exc):
    code = str(exc)
    if code == "active_owner_required":
        return _error("session_required", 401)
    if code in ("approved_offer_missing", "approved_offer_invalid"):
        return _error("offer_unavailable", 503)
    if code == "checkout_rate_limit":
        return _error("rate_limited", 429)
    if code == "complimentary_access_active":
        return _error("complimentary_access_active", 409)
    if code in ("explicit_confirmation_required", "quote_echo_mismatch"):
        return _error("invalid_confirmation", 400)
    if code in ("quote_owner_mismatch", "stale_offer", "unresolved_order",
                "payment_review_pending", "accepted_order_mismatch"):
        return _error("order_unavailable", 409)
    return _error("checkout_unavailable", 503)


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _constant(_):
    raise ValueError("nonfinite")


def _json_body():
    length = request.content_length
    if (request.mimetype != "application/json" or type(length) is not int
            or not 1 <= length <= MAX_JSON):
        raise ValueError("invalid body")
    data = request.stream.read(MAX_JSON + 1)
    if len(data) != length:
        raise ValueError("invalid body length")
    value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs,
                       parse_constant=_constant)
    if type(value) is not dict:
        raise ValueError("invalid body shape")
    return value


def _fixture_db(quotes):
    # This gate supplements (not replaces) the canonical checkout invariants.
    # No production database, memory connection or attached DB is admitted.
    if type(quotes) is not Q.CheckoutQuotes or quotes.c.in_transaction:
        return False
    rows = quotes.c.execute("PRAGMA database_list").fetchall()
    if any(row[1] not in ("main", "temp") for row in rows):
        return False
    main = [row[2] for row in rows if row[1] == "main"]
    if len(main) != 1 or not main[0]:
        return False
    path = Path(main[0])
    try:
        return (path == path.resolve(strict=True) and path.is_file()
                and path.parent.parent == Path("/tmp")
                and path.parent.name.startswith("cm-checkout-test-")
                and path.name == "canonical.sqlite")
    except (OSError, RuntimeError):
        return False


def register_fixture_checkout(app, *, quotes, now):
    """Attach only to a caller-created Flask test app and synthetic fixture."""
    if app.testing is not True or not _fixture_db(quotes) or not callable(now):
        raise ValueError("checkout fixture required")

    def guard():
        if app.testing is not True or not _fixture_db(quotes):
            return "", _error("checkout_unavailable", 503)
        if not trusted_origin(FIXTURE_ORIGIN):
            return "", _error("origin_required", 403)
        if "Authorization" in request.headers:
            return "", _error("session_required", 401)
        token = browser_token()
        if not token or authenticated_token() != token:
            return "", _error("session_required", 401)
        return token, None

    @app.post(QUOTE_PATH)
    def fixture_tochka_quote():
        token, denied = guard()
        if denied is not None:
            return denied
        try:
            if _json_body() != {}:
                return _error("invalid_request", 400)
        except (ValueError, RecursionError, BadRequest, RequestEntityTooLarge):
            return _error("invalid_request", 400)
        try:
            quote = quotes.quote(token, now())
            if type(quote) is not dict or set(quote) != _DISPLAY_FIELDS:
                return _error("checkout_unavailable", 503)
            return _response({"quote": quote})
        except Q.CheckoutError as exc:
            return _checkout_error(exc)
        except sqlite3.Error:
            return _error("checkout_unavailable", 503)

    @app.post(ACCEPT_PATH)
    def fixture_tochka_accept():
        token, denied = guard()
        if denied is not None:
            return denied
        try:
            body = _json_body()
            if (set(body) != {"quote", "confirmed"}
                    or body["confirmed"] is not True
                    or type(body["quote"]) is not dict
                    or set(body["quote"]) != _DISPLAY_FIELDS):
                return _error("invalid_confirmation", 400)
        except (ValueError, RecursionError, BadRequest, RequestEntityTooLarge):
            return _error("invalid_request", 400)
        try:
            accepted = quotes.accept(token, body["quote"], now(), confirmed=True)
            # Never serialize the dataclass: prepared includes private evidence.
            return _response({"order_id": accepted.order_id,
                              "quote_id": accepted.quote_id,
                              "amount_minor": accepted.amount_minor,
                              "period_days": accepted.period_days,
                              "state": "accepted_not_dispatched"})
        except Q.CheckoutError as exc:
            return _checkout_error(exc)
        except sqlite3.Error:
            return _error("checkout_unavailable", 503)
