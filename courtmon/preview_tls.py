"""Only the explicit built-time loopback preview trusts its ephemeral public CA."""
from contextlib import contextmanager
import tempfile
from pathlib import Path

ACCOUNT_ROUTES = frozenset(("/api/account/desktop/login", "/api/account/desktop/lease",
                            "/api/account/desktop/revoke", "/api/account/desktop/release",
                            "/api/account/desktop/payment-check"))


@contextmanager
def account_verify(server, endpoint):
    from . import build_config as cfg
    if not cfg.LOCAL_PREVIEW_BUILD:
        # Ordinary requests use their unchanged verified TLS default.
        yield None
        return
    if server != cfg.PREVIEW_SERVER or endpoint not in ACCOUNT_ROUTES:
        raise ValueError("Local preview account endpoint denied.")
    cfg.validate_local_preview(True, cfg.LOCAL_PREVIEW_CA_PEM, cfg.COMMERCIAL_BUILD,
                               cfg.DEFAULT_SERVER, cfg.UPDATE_PUBLIC_KEY_PEM,
                               cfg.UPDATE_MANIFEST_URL, cfg.PERSONAL_MOBILE_EXPERIMENT)
    # The only file here is the public CA; no private key, session, or token.
    # Per-request verify path, never a global Requests/certifi or OS trust change.
    with tempfile.TemporaryDirectory(prefix="courtmon-preview-ca-") as directory:
        ca = Path(directory) / "ca.pem"
        with ca.open("xb") as f:
            f.write(cfg.LOCAL_PREVIEW_CA_PEM)
        yield str(ca)
