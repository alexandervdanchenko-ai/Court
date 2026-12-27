"""Closed one-order checkout composition; ONLY isolated fixture registration exists.

The approved commercial product is a nonexclusive software license. The existing
provider contract supports service only; a matching real fiscal policy has not
been verified. No production constructor, config flag, app factory inclusion,
worker schedule or route registration may be used on this revision.
"""
from dataclasses import dataclass
from pathlib import Path
import sqlite3
import tempfile

from flask import request
from werkzeug.exceptions import BadRequest, RequestEntityTooLarge

from . import tochka_checkout_quote as Q
from . import tochka_checkout_routes as H
from . import tochka_production_checkout as C
from . import tochka_production_transport as L
from . import tochka_provider_contract as P
from . import tochka_purchase_reservation as R
from . import registration_acceptance as A
from .owner_complimentary import has_active_grant
from .web_auth import authenticated_token, browser_token, trusted_origin

QUOTE = "/__fixture__/tochka/closed/quote"
ACCEPT = "/__fixture__/tochka/closed/accept"
DISPATCH = "/__fixture__/tochka/closed/dispatch"


class PilotUnavailable(ValueError):
    pass


def register_production_pilot(*args, **kwargs):
    """Fail closed even if enabled=True or a legacy service policy is supplied."""
    raise PilotUnavailable("nonexclusive_license_fiscal_mapping_unapproved")


@dataclass(frozen=True)
class Admission:
    account_id: int
    firm_id: int
    created_at: int
    registration_policy: A.Policy
    quote_terms_version: str
    quote_terms_sha256: str
    quote_id: str | None = None

    def validate(self):
        if any(type(x) is not int or x <= 0 for x in (self.account_id, self.firm_id, self.created_at)):
            raise PilotUnavailable("ordinary_admission_required")
        self.registration_policy.validate()
        if (not P._match(self.quote_terms_version, A._VERSION)
                or not P._match(self.quote_terms_sha256, P._DIGEST)
                or (self.quote_id is not None and not P._match(self.quote_id, Q.TC._ID))):
            raise PilotUnavailable("ordinary_admission_required")


def _fixture(app, q):
    # This is an additional fixture barrier, not production authority.
    if app.testing is not True or type(q) is not Q.CheckoutQuotes or q.c.in_transaction:
        return False
    try:
        rows = q.c.execute("PRAGMA database_list").fetchall()
        if any(row[1] not in ("main", "temp") for row in rows):
            return False
        main = [Path(row[2]) for row in rows if row[1] == "main" and row[2]]
        if len(main) != 1:
            return False
        path = main[0]
        return (path == path.resolve(strict=True) and path.is_file() and
                path.parent.parent == Path(tempfile.gettempdir()).resolve(strict=True) and
                path.parent.name.startswith(("cm-checkout-test-", "cm-reservation-test-")) and
                path.name == "canonical.sqlite")
    except (OSError, RuntimeError, sqlite3.Error):
        return False


class FixturePilot:
    """Synthetic boundary using the real canonical quote/production adapter.

    Phase 1 issues a quote to one verified ordinary account (no bank operation).
    Phase 2 the fixture operator pins that quote ID and the buyer confirms it.
    Phase 3 the fixture operator creates the already-reviewed adapter bound to
    the resulting canonical order and request digest. No browser values are
    accepted as payment evidence; no raw session token is persisted here.
    """
    def __init__(self, app, *, quotes, admission, now, checkout=None):
        if not _fixture(app, quotes) or type(admission) is not Admission or not callable(now):
            raise PilotUnavailable("isolated_fixture_required")
        admission.validate()
        if checkout is not None and (type(checkout) is not C.ProductionCheckout or checkout.r.c is not quotes.c
                                     or admission.quote_id is None):
            raise PilotUnavailable("bound_fixture_worker_required")
        self.app, self.q, self.a, self.now, self.checkout = app, quotes, admission, now, checkout

    def _require_fixture(self):
        if not _fixture(self.app, self.q):
            raise PilotUnavailable("isolated_fixture_required")

    def _ordinary(self, token):
        self._require_fixture()
        now = self.now()
        row, _ = self.q._owner(token, now)
        a, policy = self.a, self.a.registration_policy
        proof = self.q.c.execute("SELECT offer_version,offer_sha256,consent_version,consent_sha256,accepted_at "
                                 "FROM registration_acceptance WHERE account_id=?", (a.account_id,)).fetchone()
        if ((row["id"], row["firm_id"], row["created_at"]) != (a.account_id, a.firm_id, a.created_at)
                or proof is None or tuple(proof) != (policy.offer_version, policy.offer_sha256,
                    policy.consent_version, policy.consent_sha256, a.created_at)
                or has_active_grant(self.q.c, a.firm_id)):
            raise PilotUnavailable("ordinary_admission_required")
        return now

    def _terms(self, quote, *, pinned=False):
        if (type(quote) is not dict or set(quote) != H._DISPLAY_FIELDS or
                (quote["terms_version"], quote["terms_sha256"], quote["amount_minor"],
                 quote["currency"], quote["period_days"], quote["payment_method"]) !=
                (self.a.quote_terms_version, self.a.quote_terms_sha256, 200000, "RUB", 30, "sbp")
                or quote["manual"] is not True or quote["auto_renew"] is not False
                or (pinned and (self.a.quote_id is None or quote["quote_id"] != self.a.quote_id))):
            raise PilotUnavailable("approved_quote_required")

    def quote(self, token):
        now = self._ordinary(token)
        # Only the pre-pin admission phase may issue a quote; no replacement
        # or new quote after the fixture operator pins one, even after credit.
        if self.a.quote_id is not None:
            raise PilotUnavailable("approved_quote_required")
        quote = self.q.quote(token, now)
        self._terms(quote)
        return quote

    def accept(self, token, quote):
        now = self._ordinary(token)
        self._terms(quote, pinned=True)
        return self.q.accept(token, quote, now, confirmed=True)

    def _bound_worker(self, accepted):
        if self.checkout is None or self.a.quote_id is None:
            raise PilotUnavailable("bound_fixture_worker_required")
        # The canonical purchase authorization and transport manifest independently
        # bind account/order/quote/terms and exact digest, including replay.
        auth, _ = self.checkout.r._bound(accepted.prepared)
        if ((auth["account_id"], auth["firm_id"], auth["quote_id"]) !=
                (self.a.account_id, self.a.firm_id, self.a.quote_id)):
            raise PilotUnavailable("approved_order_required")
        self.checkout.transport._bind(accepted.prepared)
        self.checkout.transport._approved_offer(self.checkout.r, accepted.prepared)

    def dispatch(self, token, quote):
        now = self._ordinary(token)
        self._terms(quote, pinned=True)
        if self.checkout is None:
            raise PilotUnavailable("bound_fixture_worker_required")
        # No implicit creation during dispatch; the exact accepted row must exist.
        if self.q.c.execute(f"SELECT 1 FROM {Q.ACCEPT} WHERE quote_id=?", (self.a.quote_id,)).fetchone() is None:
            raise PilotUnavailable("approved_order_required")
        accepted = self.q.accept(token, quote, now, confirmed=True)
        self._bound_worker(accepted)
        return self.checkout.dispatch(accepted.prepared, token)

    def reconcile(self):
        """Operator-only, not an HTTP endpoint. No current browser token needed.

        Even after admission/dispatch deadline, only the previously approved
        canonical order can reconcile. ProductionCheckout rechecks independent
        GET and the durable settlement kernel; no receipt or callback input.
        """
        self._require_fixture()
        if self.checkout is None or self.a.quote_id is None:
            raise PilotUnavailable("bound_fixture_worker_required")
        # Reconstruct the previously accepted order from the persisted canonical
        # rows, never from browser data or an in-memory object left by dispatch.
        auth = self.q.c.execute(f"SELECT * FROM {R.AUTH} WHERE quote_id=?", (self.a.quote_id,)).fetchone()
        prior = self.q.c.execute(f"SELECT * FROM {Q.ACCEPT} WHERE quote_id=?", (self.a.quote_id,)).fetchone()
        owner = self.q.c.execute("SELECT id,firm_id,email,created_at FROM personal_accounts WHERE id=?",
                                 (self.a.account_id,)).fetchone()
        if (auth is None or prior is None or owner is None or
                (auth["account_id"], auth["firm_id"], auth["order_id"]) !=
                (self.a.account_id, self.a.firm_id, prior["order_id"]) or
                (owner["firm_id"], owner["created_at"]) != (self.a.firm_id, self.a.created_at)):
            raise PilotUnavailable("approved_order_required")
        offer, fiscal, _ = self.q._offer(auth["version"], auth["accepted_at"])
        prepared = self.q._prepared(offer, fiscal, owner, prior["order_id"], prior["consent_digest"])
        accepted = Q.AcceptedPurchase(prior["order_id"], self.a.quote_id, offer["amount_minor"], 30, prepared)
        self._bound_worker(accepted)
        return self.checkout.reconcile(prepared)


def register_fixture_pilot(app, *, quotes, admission, now, checkout=None):
    pilot = FixturePilot(app, quotes=quotes, admission=admission, now=now, checkout=checkout)

    def guard():
        pilot._require_fixture()
        if not trusted_origin(H.FIXTURE_ORIGIN):
            return "", H._error("origin_required", 403)
        token = browser_token()
        if "Authorization" in request.headers or not token or authenticated_token() != token:
            return "", H._error("session_required", 401)
        return token, None

    def run(kind):
        try:
            token, denied = guard()
            if denied is not None:
                return denied
            body = H._json_body()
            if kind == "quote":
                if body != {}:
                    return H._error("invalid_request", 400)
                return H._response({"quote": pilot.quote(token)})
            if set(body) != {"quote", "confirmed"} or body["confirmed"] is not True:
                return H._error("invalid_confirmation", 400)
            if kind == "accept":
                accepted = pilot.accept(token, body["quote"])
                return H._response({"order_id": accepted.order_id, "quote_id": accepted.quote_id,
                    "amount_minor": accepted.amount_minor, "period_days": accepted.period_days,
                    "state": "accepted_not_dispatched"})
            link = pilot.dispatch(token, body["quote"])
            # Never serialize prepared/provider data. Existing adapter returns
            # only independently corroborated link to the current web session.
            return H._response({"state": "link_ready" if link else "held",
                                "link": link.payment_link if link else None})
        except Q.CheckoutError as exc:
            return H._checkout_error(exc)
        except PilotUnavailable:
            return H._error("pilot_unavailable", 503)
        except (sqlite3.Error, P.ProviderContractError, R.ReservationError, L.LiveTransportError):
            return H._error("pilot_unavailable", 503)
        except (ValueError, RecursionError, BadRequest, RequestEntityTooLarge):
            return H._error("invalid_request", 400)

    app.add_url_rule(QUOTE, "closed_pilot_quote", lambda: run("quote"), methods=["POST"])
    app.add_url_rule(ACCEPT, "closed_pilot_accept", lambda: run("accept"), methods=["POST"])
    app.add_url_rule(DISPATCH, "closed_pilot_dispatch", lambda: run("dispatch"), methods=["POST"])
    return pilot
