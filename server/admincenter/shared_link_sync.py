"""Dormant in-process list protocol. No HTTP, startup migration or client activation.

Only a synthetic harness may provision a fresh channel per credential/device.
A version identifies one accepted change. Exact retries use the original base
and operation, never an externally chosen account, case or idempotency key.
"""
import base64
import hashlib
import secrets

from cryptography.exceptions import InvalidTag

from courtmon import sync
from courtmon.shared_link_view import canonical_link
from .accounts import AuthError
from .mobile_authority import MobileAuthority, Unavailable


class Conflict(ValueError):
    """Refresh the complete view before issuing a new change."""


_SCHEMA = """CREATE TABLE IF NOT EXISTS shared_link_changes(
    owner INTEGER NOT NULL REFERENCES personal_accounts(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision>0),
    link_id BLOB NOT NULL CHECK(length(link_id)=32),
    removed INTEGER NOT NULL CHECK(removed IN (0,1)),
    url TEXT,
    PRIMARY KEY(owner,revision),
    CHECK(removed=0 OR url IS NULL)
) WITHOUT ROWID"""


def _link(owner, url):
    # Never silently discard a query or accept private extensions on input.
    if canonical_link(url) != url:
        raise ValueError("Noncanonical link")
    # Owner-local sync identifier only, never a court-issued case identity.
    return hashlib.sha256(f"shared-link/1:{owner}:{url}".encode("utf-8")).digest()


class SharedLinks:
    def __init__(self, authority, *, enabled=False):
        if enabled is not True or not isinstance(authority, MobileAuthority):
            raise Unavailable("Shared links disabled")
        self._authority = authority
        with authority._transaction() as db:
            db.execute(_SCHEMA)
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS shared_link_live "
                       "ON shared_link_changes(owner,link_id) WHERE url IS NOT NULL")

    def _owner(self, token, device):
        auth = self._authority
        if type(token) is not str or type(device) is not str:
            raise Unavailable()
        if token.startswith("pm2_"):
            return auth.authorize_locked(token, device).account_id
        try:
            row = auth.accounts.desktop_payment_owner(token, device)
        except AuthError:
            raise Unavailable() from None
        now = auth.accounts.now()
        if not row or min(row["lease_until"], row["expires_at"]) <= now:
            raise Unavailable()
        auth._paid_until(row["firm_id"], now)
        return row["account_id"]

    def channel(self, token, device):
        """Lab-only trusted bootstrap. No keys or credentials written to disk."""
        with self._authority._transaction():
            bound_owner = self._owner(token, device)
        key = secrets.token_bytes(32)

        def exchange(packet):
            try:
                if type(packet) is not str or not 1 <= len(packet) <= 8192:
                    raise ValueError()
                if base64.b64encode(base64.b64decode(packet, validate=True)).decode("ascii") != packet:
                    raise ValueError()
                request = sync.unseal(key, packet)
            except (InvalidTag, ValueError, RecursionError):
                raise Unavailable() from None
            # Reauthorize even reads and retries. Commit before returning.
            with self._authority._transaction() as db:
                owner = self._owner(token, device)
                if owner != bound_owner:
                    raise Unavailable()
                result = self._apply(db, owner, request)
                response = sync.seal(key, {
                    "reply_to": hashlib.sha256(packet.encode("ascii")).hexdigest(),
                    "result": result,
                })
                if self._owner(token, device) != owner:
                    raise Unavailable()
            return response

        return key, exchange

    @staticmethod
    def _apply(db, owner, request):
        # Fixed arrays only. No object fields, duplicate keys or opaque metadata.
        if type(request) is not list:
            raise ValueError("Invalid request")
        head = db.execute("SELECT COALESCE(MAX(revision),0) FROM shared_link_changes "
                          "WHERE owner=?", (owner,)).fetchone()[0]
        if request == ["read"]:
            links = []
            for row in db.execute("SELECT url,link_id FROM shared_link_changes "
                                  "WHERE owner=? AND url IS NOT NULL ORDER BY url", (owner,)):
                if _link(owner, row["url"]) != row["link_id"]:
                    raise Unavailable()
                links.append(row["url"])
            return {"revision": head, "links": links}

        if len(request) != 3:
            raise ValueError("Invalid change")
        op, base, url = request
        if op not in ("add", "remove") or type(base) is not int or not 0 <= base < 2**63-1:
            raise ValueError("Invalid change")
        link_id = _link(owner, url)
        removed = op == "remove"
        revision = base + 1
        if revision != head + 1:
            prior = db.execute("SELECT link_id,removed FROM shared_link_changes "
                               "WHERE owner=? AND revision=?", (owner, revision)).fetchone()
            if prior and (prior["link_id"], prior["removed"]) == (link_id, removed):
                return {"accepted": revision}  # receipt only, never a current view
            raise Conflict("Stale or future base")

        live = db.execute("SELECT revision FROM shared_link_changes WHERE owner=? "
                          "AND link_id=? AND url IS NOT NULL", (owner, link_id)).fetchone()
        if bool(live) != removed:
            raise Conflict("Incompatible membership")
        if removed:
            # Drop the old URL. Keep only the receipt and deletion marker.
            db.execute("UPDATE shared_link_changes SET url=NULL WHERE owner=? AND revision=?",
                       (owner, live["revision"]))
        db.execute("INSERT INTO shared_link_changes(owner,revision,link_id,removed,url) "
                   "VALUES(?,?,?,?,?)", (owner, revision, link_id, removed, None if removed else url))
        return {"accepted": revision}
