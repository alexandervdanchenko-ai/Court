"""Browser sessions: opaque HttpOnly cookie and a session-bound CSRF digest."""
import hashlib
import hmac
import re
from urllib.parse import urlsplit

from flask import request

SESSION_COOKIE = "__Host-CourtMonitorSession"
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
_CSRF = re.compile(r"[a-f0-9]{64}")


def csrf_for(token):
    return hashlib.sha256(("court-browser-csrf-v1:" + token).encode("ascii")).hexdigest()


def browser_token():
    raw = request.cookies.get(SESSION_COOKIE, "")
    return raw if _TOKEN.fullmatch(raw) else ""


def bearer_token():
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer ") and _TOKEN.fullmatch(header[7:]):
        return header[7:]
    return ""


def authenticated_token():
    # An explicit but invalid Authorization header must never fall back to a cookie.
    if "Authorization" in request.headers:
        return bearer_token()
    raw = browser_token()
    if not raw:
        return ""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        supplied = request.headers.get("X-Court-CSRF", "")
        if not _CSRF.fullmatch(supplied) or not hmac.compare_digest(supplied, csrf_for(raw)):
            return ""
    return raw


def trusted_origin(public_base):
    try:
        base = urlsplit(public_base)
        if (base.scheme != "https" or not base.hostname or base.username or base.password
                or base.path not in ("", "/") or base.query or base.fragment
                or base.port not in (443, None)):
            return False
        return request.headers.get("Origin") == "https://" + base.netloc
    except (ValueError, TypeError):
        return False


def set_browser_cookie(response, token, ttl):
    response.set_cookie(SESSION_COOKIE, token, max_age=ttl, secure=True,
                        httponly=True, samesite="Lax", path="/")
    return response


def clear_browser_cookie(response):
    response.delete_cookie(SESSION_COOKIE, secure=True, httponly=True,
                           samesite="Lax", path="/")
    return response
