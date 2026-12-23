"""Local pilot uses one compile-scoped CA, never OS/global certificate trust."""
from contextlib import contextmanager
import tempfile
from pathlib import Path

ACCOUNT_ROUTES = frozenset((
    "/api/account/register", "/api/account/verify", "/api/account/reset", "/api/account/reset/complete",
    "/api/account/desktop/login", "/api/account/desktop/lease",
    "/api/account/desktop/revoke", "/api/account/desktop/release",
    "/api/account/desktop/payment-check", "/api/account/desktop/support/reports",
    "/api/account/desktop/support/mail-ticket", "/api/pilot/desktop/checkout",
))


@contextmanager
def account_verify(server, endpoint, body):
    from . import build_config as cfg
    if not cfg.LOCAL_PILOT_BUILD:
        yield None
        return
    if (server != cfg.LOCAL_PILOT_SERVER or endpoint not in ACCOUNT_ROUTES):
        raise ValueError("Local pilot account endpoint denied.")
    if "email" in body:
        email = body["email"]
        if not isinstance(email, str) or not email.strip().lower().endswith(".invalid"):
            raise ValueError("Only synthetic email addresses ending in .invalid are allowed.")
    cfg.validate_local_pilot(True, cfg.LOCAL_PILOT_CA_PEM, cfg.COMMERCIAL_BUILD, cfg.DEFAULT_SERVER,
                             cfg.UPDATE_PUBLIC_KEY_PEM, cfg.UPDATE_MANIFEST_URL, cfg.PERSONAL_MOBILE_EXPERIMENT)
    with tempfile.TemporaryDirectory(prefix="courtmon-local-pilot-ca-") as directory:
        ca = Path(directory) / "ca.pem"
        with ca.open("xb") as f:
            f.write(cfg.LOCAL_PILOT_CA_PEM)
        yield str(ca)
