"""Dormant mobile cabinet projection. No route, payment or data grant.

The caller must supply the separate mobile authority, never the web/desktop
session or legacy reader. Existing authority checks and the read occur in one
transaction. This is not a replacement for live authorization.
"""
from .mobile_authority import MobileAuthority, Unavailable

DISPLAY_TTL = 60


def read_mobile_cabinet(authority, raw, device_id, *, enabled=False):
    """Return only self-account status from the current authorized phone slot.

    This baseline has ordinary trial/paid firm entitlement only. Complimentary
    owner support must be integrated with the current canonical server authority
    before enabling an actual production mobile cabinet.
    """
    if enabled is not True or not isinstance(authority, MobileAuthority):
        raise Unavailable("Mobile cabinet unavailable")
    with authority._transaction() as db:
        identity = authority.authorize_locked(raw, device_id)
        account = db.execute(
            "SELECT email,trial_until FROM personal_accounts WHERE id=? AND firm_id=?",
            (identity.account_id, identity.firm_id),
        ).fetchone()
        now = authority.accounts.now()
        if account is None or identity.access_until <= now:
            raise Unavailable("Mobile cabinet unavailable")
        # The same authority already checked firm status, payment review and
        # expiry. The actual firm boundary, not the capped phone TTL, determines
        # trial vs active access. This is not a payment settlement record. Never
        # infer an owner privilege from a long lease.
        paid_until = authority._paid_until(identity.firm_id, now)
        trial_until = account["trial_until"]
        if type(trial_until) is not int or trial_until <= 0:
            raise Unavailable("Mobile cabinet unavailable")
        return {
            "email": account["email"],
            "state": "trial" if paid_until <= trial_until else "active",
            "checked_at": now,
            "access_until": identity.access_until,
            "display_until": min(identity.access_until, now + DISPLAY_TTL),
        }
