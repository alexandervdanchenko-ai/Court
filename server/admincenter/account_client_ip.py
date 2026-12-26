"""Account throttling identity at an explicitly trusted local proxy boundary."""
import ipaddress

from flask import abort, current_app, request

_HEADER = "X-CourtMonitor-Client-IP"
_SETTING = "COURTMON_TRUST_LOCAL_CLIENT_IP"


def _canonical(value):
    # A single IP literal only; never parse a chain, port, scope or hostname.
    if not isinstance(value, str) or not value or len(value) > 45:
        return None
    if "%" in value or any(c.isspace() for c in value):
        return None
    try:
        addr = ipaddress.ip_address(value)
    except ValueError:
        return None
    return str(getattr(addr, "ipv4_mapped", None) or addr)


def account_client_ip():
    peer = _canonical(request.remote_addr)
    # Only the exact local endpoint may supply this dedicated header, and
    # only under explicit server-side configuration. No generic forwarding
    # or client-supplied header is an identity authority.
    if current_app.config.get(_SETTING, False) is True and peer in ("127.0.0.1", "::1"):
        forwarded = _canonical(request.headers.get(_HEADER))
        if forwarded is None:
            abort(400, description="Invalid trusted proxy client identity.")
        return forwarded
    return peer or "unknown"
