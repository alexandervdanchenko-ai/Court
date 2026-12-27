"""Runnable isolated invited buyer HTTP composition; never a production WSGI.

The active account WSGI remains owner-only. Actual license fiscal mapping and
separately approved production service/credential/admission are still missing.
This fixture uses actual account routes and the source-only bound checkout worker.
"""
from flask import jsonify, request
from . import accounts as AC
from . import tochka_closed_pilot as B
from . import tochka_checkout_routes as H
from . import tochka_checkout_quote as Q


class PilotRuntimeUnavailable(ValueError):
    pass


def create_production_pilot(*args, **kwargs):
    raise PilotRuntimeUnavailable("license_fiscal_mapping_and_production_runtime_unapproved")


def configure_fixture_runtime(app, *, storage, quotes, now, mailer=None, registration=None,
                              admission=None, checkout=None):
    """One of two phases: invited signup OR pinned buyer checkout/lease.

    This is not a production route registration or credential loader. The
    fixture's caller owns disposable storage, clock, fictional mail and adapter.
    No account profile/legacy payment, renew, reset, staff/public routes exposed.
    """
    if (not B._fixture(app,quotes) or storage.conn is not quotes.c or not callable(now)
            or (registration is None)==(admission is None)
            or "ACCOUNTS" in app.config):
        raise PilotRuntimeUnavailable("isolated_fixture_required")
    app.config["PUBLIC_BASE_URL"]=H.FIXTURE_ORIGIN
    AC.register_accounts(app,storage,mailer=mailer,clock=now)
    service=app.config["ACCOUNTS"]
    allowed={"desktop_login","desktop_lease","browser_login"}
    pilot=None
    if registration is not None:
        if type(registration) is not dict or set(registration)!={"policy","offer_bytes","consent_bytes",
                                         "fingerprint","expected_digest","expires_at"} or not callable(mailer):
            raise PilotRuntimeUnavailable("invited_fixture_required")
        service.configure_invited_ordinary_registration(**registration)
        allowed.update(("account_register","account_verify"))
    else:
        pilot=B.register_fixture_pilot(app,quotes=quotes,admission=admission,now=now,checkout=checkout)
        allowed.update(("closed_pilot_quote","closed_pilot_accept","closed_pilot_dispatch"))

    @app.before_request
    def isolated_stage_gate():
        if (not B._fixture(app,quotes) or request.method!="POST" or request.endpoint not in allowed):
            return jsonify({"error":"fixture_not_available"}),404,{"Cache-Control":"no-store"}
    return service,pilot
