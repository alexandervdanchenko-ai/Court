"""Common fixed staff HTTPS origin validation; no network or authentication."""
import re
from urllib.parse import urlsplit


def staff_url(origin):
    """Fixed HTTPS DNS origin, with no arbitrary paths, ports, credentials or local issuer."""
    if not isinstance(origin, str) or not re.fullmatch(r"https://[A-Za-z0-9.-]+/?", origin):
        return None
    try:
        p = urlsplit(origin)
        host = p.hostname
        if not host or p.username is not None or p.password is not None or p.query or p.fragment or p.path not in ("", "/"):
            return None
        # DNS name only, not localhost/private IP or redirect-by-query.
        if (len(host) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?", host)
                or host.endswith((".localhost", ".local", ".internal", ".invalid", ".example", ".test"))):
            return None
        return "https://" + host + "/staff"
    except ValueError:
        return None
