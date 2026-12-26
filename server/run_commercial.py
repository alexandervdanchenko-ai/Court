"""Separate WSGI entrypoint for account/staff acceptance, not payment."""
import os
from deploy_commercial_preflight import commercial_is_ready, DB_PATH

# Explicit endpoints, never new payment/provider surface. Future routes are
# denied until separately reviewed, not admitted by a broad path prefix.
CORE = frozenset(("health", "pubkey", "account_login", "browser_login",
    "desktop_login", "desktop_lease", "desktop_revoke", "desktop_release",
    "account_me", "account_logout", "cabinet_page", "orders", "personal_checkout_status", "list_reports", "submit_report", "desktop_report"))
# Mail availability authorizes reset only; registration remains closed.
MAIL = frozenset(("account_reset", "account_reset_complete", "reset_page"))
STAFF = frozenset(("staff_login", "staff_logout", "staff_me", "staff_accounts",
    "staff_payments", "staff_account", "staff_import_email",
    "staff_report", "staff_license", "staff_audit", "staff_page"))

def restrict_account_stage(app, *, mail, staff):
    from flask import request, jsonify
    # Display-only trusted stage context. Registration remains closed independently of mail.
    app.config["COURTMON_ACCOUNT_STAGE"] = "read-only"
    app.config["COURTMON_ACCOUNT_STAGE_MAIL"] = mail is True
    # Compare endpoint and method; no authority added to existing handlers.
    @app.before_request
    def commercial_stage_gate():
        endpoint = request.endpoint
        allowed = endpoint in CORE or (mail and endpoint in MAIL) or (staff and endpoint in STAFF)
        if endpoint == "static":
            name = (request.view_args or {}).get("filename")
            allowed = name in ("account.css", "account_cabinet.js") or (mail and name == "account_challenge.js") or (
                staff and name in ("staff.css", "staff.js"))
        if not allowed:
            return jsonify({"error": "Функция недоступна на данном этапе."}), 404, {"Cache-Control":"no-store"}
    return app

def build_app():
    if not commercial_is_ready():
        raise RuntimeError("WSGI_COMMERCIAL_ACCOUNTS_NOT_READY")
    from admincenter import create_app
    from admincenter.mailer import mailer_from_env
    mail = os.environ.get("COMMERCIAL_ACCOUNT_MAIL_ENABLED") == "1"
    staff = os.environ.get("STAFF_DASHBOARD_ENABLED") == "1"
    return restrict_account_stage(create_app(DB_PATH, account_mailer=mailer_from_env() if mail else None),
                                  mail=mail, staff=staff)

if __name__ == "__main__":
    raise SystemExit("WSGI only")
app = build_app()
