"""Separate WSGI entrypoint for account/staff acceptance, not payment."""
import os
from deploy_commercial_preflight import commercial_is_ready, owner_enrollment_key_from_env, DB_PATH

# Explicit endpoints, never new payment/provider surface. Future routes are
# denied until separately reviewed, not admitted by a broad path prefix.
CORE = frozenset(("health", "pubkey", "account_login", "browser_login",
    "desktop_login", "desktop_lease", "desktop_revoke", "desktop_release",
    "account_me", "account_logout", "cabinet_page", "orders", "personal_checkout_status", "list_reports", "submit_report", "desktop_report"))
# Mail alone authorizes reset only; ordinary registration is separately admitted.
MAIL = frozenset(("account_reset", "account_reset_complete", "reset_page"))
OWNER_REGISTRATION = frozenset(("account_register", "account_verify", "verify_page"))
# This commercial stage is read-only for business records. Authentication
# itself may create/revoke a staff session; existing origin/MFA/role checks stay.
STAFF_READ = frozenset(("staff_me", "staff_accounts", "staff_payments",
    "staff_account", "staff_audit", "staff_page"))
STAFF_SESSION = frozenset(("staff_login", "staff_logout"))

def _owner_enrollment_pending(service):
    """Read-only availability; Accounts still authenticates the exact pending email."""
    try:
        from admincenter.owner_complimentary import TABLE, installed
        if not installed(service.db):
            return False
        row = service.db.execute(
            f"SELECT email_fingerprint,approved_at FROM {TABLE} WHERE singleton=1 "
            "AND account_id IS NULL AND firm_id IS NULL AND account_created_at IS NULL "
            "AND bound_at IS NULL AND revoked_at IS NULL AND revocation_ref IS NULL").fetchone()
        if row is None:
            return False
        import re
        return (type(row["approved_at"]) is int and 0 <= row["approved_at"] <= service.now()
                and type(row["email_fingerprint"]) is str
                and re.fullmatch(r"[a-f0-9]{64}", row["email_fingerprint"]) is not None)
    except Exception:
        return False


def restrict_account_stage(app, *, mail, staff, owner_enrollment_key=None, trust_local_client_ip=False, ordinary_invite=None, ordinary_public=None):
    from flask import request, jsonify
    if type(trust_local_client_ip) is not bool:
        raise ValueError("Invalid trusted client identity policy")
    app.config["COURTMON_TRUST_LOCAL_CLIENT_IP"] = trust_local_client_ip
    # A trusted stage always restricts registration, including absent key.
    service = app.config["ACCOUNTS"]
    fingerprint = None
    if (mail is True and type(owner_enrollment_key) is bytes and len(owner_enrollment_key) == 32
            and len(set(owner_enrollment_key)) >= 2):
        from admincenter.owner_complimentary import fingerprint as owner_fingerprint
        fingerprint = lambda email: owner_fingerprint(email, owner_enrollment_key)
    from ordinary_registration_stage import compose as compose_invite
    from ordinary_public_registration_stage import compose as compose_public
    ordinary_available = public_available = None
    if mail is True:
        if ordinary_public is None:
            ordinary_available = compose_invite(service, ordinary_invite)
        elif ordinary_invite is None and trust_local_client_ip is True:
            public_available = compose_public(service, ordinary_public)
    if ordinary_available is None and public_available is None:
        service.configure_owner_enrollment(fingerprint)

    def enrollment_available():
        return ordinary_available is None and public_available is None and fingerprint is not None and _owner_enrollment_pending(service)

    def registration_available():
        return (enrollment_available() or (ordinary_available is not None and ordinary_available())
                or (public_available is not None and public_available()))

    # Read-only UI context; never an authority for Accounts or a public grant flag.
    app.config["COURTMON_ACCOUNT_STAGE"] = "read-only"
    app.config["COURTMON_ACCOUNT_STAGE_MAIL"] = mail is True
    app.config["COURTMON_OWNER_ENROLLMENT_AVAILABLE"] = enrollment_available
    app.config["COURTMON_REGISTRATION_AVAILABLE"] = registration_available
    app.config["COURTMON_ORDINARY_INVITE_AVAILABLE"] = ordinary_available
    app.config["COURTMON_ORDINARY_PUBLIC_AVAILABLE"] = public_available
    app.config["COURTMON_STAFF_STAGE"] = "read-only" if staff is True else "disabled"
    # Compare endpoint and method; no authority added to existing handlers.
    @app.before_request
    def commercial_stage_gate():
        endpoint = request.endpoint
        allowed = (endpoint in CORE or (mail and endpoint in MAIL)
                   or (endpoint in OWNER_REGISTRATION and registration_available() and (
                       (endpoint in ("account_register", "account_verify") and request.method == "POST")
                       or (endpoint == "verify_page" and request.method in ("GET", "HEAD")))))
        if staff is True:
            allowed = allowed or (endpoint in STAFF_READ and request.method in ("GET","HEAD")) or (
                endpoint in STAFF_SESSION and request.method == "POST")
        if endpoint == "static":
            name = (request.view_args or {}).get("filename")
            allowed = name in ("account.css", "account_cabinet.js") or (mail and name == "account_challenge.js") or (
                staff is True and request.method in ("GET","HEAD") and name in ("staff.css", "staff.js"))
        if not allowed:
            return jsonify({"error": "Функция недоступна на данном этапе."}), 404, {"Cache-Control":"no-store"}
    return app

def build_app():
    if not commercial_is_ready():
        raise RuntimeError("WSGI_COMMERCIAL_ACCOUNTS_NOT_READY")
    from admincenter import create_app
    from admincenter.mailer import mailer_from_env
    proxy_identity = os.environ.get("COMMERCIAL_TRUST_LOCAL_CLIENT_IP", "0")
    if proxy_identity not in ("0", "1"):
        raise RuntimeError("INVALID_COMMERCIAL_TRUST_LOCAL_CLIENT_IP")
    mail = os.environ.get("COMMERCIAL_ACCOUNT_MAIL_ENABLED") == "1"
    staff = os.environ.get("STAFF_DASHBOARD_ENABLED") == "1"
    mailer = mailer_from_env() if mail else None
    # Startup preflight already verifies this, but never open the owner feature
    # if the actual transport is unavailable at composition time.
    owner_key = owner_enrollment_key_from_env(os.environ) if mailer is not None else None
    app = create_app(DB_PATH, account_mailer=mailer)
    from ordinary_registration_stage import from_env as invite_from_env, PREFIX as INVITE_PREFIX
    from ordinary_public_registration_stage import from_env as public_from_env, PREFIX as PUBLIC_PREFIX
    invite = public = None
    invite_present = any(key.startswith(INVITE_PREFIX) for key in os.environ)
    public_present = any(key.startswith(PUBLIC_PREFIX) for key in os.environ)
    if public_present and not invite_present:
        public = public_from_env(os.environ, mail=mailer is not None and mail, trusted_proxy=proxy_identity == "1")
    elif not public_present:
        invite = invite_from_env(os.environ, now=app.config["ACCOUNTS"].now(),
                                 mail=mailer is not None and mail, owner_key=owner_key)
    return restrict_account_stage(app, mail=mail and mailer is not None, staff=staff,
                                  owner_enrollment_key=owner_key, trust_local_client_ip=proxy_identity == "1",
                                  ordinary_invite=invite, ordinary_public=public)

if __name__ == "__main__":
    raise SystemExit("WSGI only")
app = build_app()
