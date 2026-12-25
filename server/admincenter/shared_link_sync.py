"""Dormant in-process list protocol. No HTTP, startup migration or client activation.

Only a synthetic harness may provision a fresh channel per credential/device.
A version identifies one accepted change. Exact retries use the original base
and operation, never an externally chosen account, case or idempotency key.
"""
import base64
import hashlib
import secrets
from threading import Lock
from time import monotonic
from weakref import WeakValueDictionary

from cryptography.exceptions import InvalidTag

from courtmon import mosgorsud, shared_link_view, sync
from courtmon.shared_link_view import canonical_link
from .accounts import AuthError
from .keys import canonical
from .mobile_authority import MobileAuthority, Unavailable, _normalize_sql


class Conflict(ValueError):
    """Refresh the complete view before issuing a new change."""


class ResponseTooLarge(Unavailable):
    """The full snapshot cannot be represented within the transport budget."""


# Same plaintext budget as the personal snapshot. No limit on row count.
MAX_REPLY_BYTES = 4 * 1024 * 1024
_INDEX = ("CREATE UNIQUE INDEX shared_link_live "
          "ON shared_link_changes(owner,link_id) WHERE url IS NOT NULL")
_SCHEMA = """CREATE TABLE shared_link_changes(
    owner INTEGER NOT NULL REFERENCES personal_accounts(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL CHECK(revision>0),
    link_id BLOB NOT NULL CHECK(length(link_id)=32),
    removed INTEGER NOT NULL CHECK(removed IN (0,1)),
    url TEXT,
    PRIMARY KEY(owner,revision),
    CHECK(removed=0 OR url IS NULL)
) WITHOUT ROWID"""


def _verify_schema(db, *, initialize=False):
    # SQLite strips IF NOT EXISTS in sqlite_master, including on the original DB.
    if (db.execute("PRAGMA ignore_check_constraints").fetchone()[0]
            or db.execute("SELECT 1 FROM sqlite_temp_master WHERE name COLLATE NOCASE "
                          "IN ('shared_link_changes','shared_link_live')").fetchone()):
        raise Unavailable()
    rows = db.execute(
        "SELECT type,name,sql FROM main.sqlite_master WHERE name COLLATE NOCASE "
        "IN ('shared_link_changes','shared_link_live') OR tbl_name='shared_link_changes' COLLATE NOCASE"
    ).fetchall()
    if not rows and initialize:
        db.execute(_SCHEMA)
        db.execute(_INDEX)
        return _verify_schema(db)
    actual = {(kind, name): _normalize_sql(sql) for kind, name, sql in rows}
    if actual != {("table", "shared_link_changes"): _normalize_sql(_SCHEMA),
                  ("index", "shared_link_live"): _normalize_sql(_INDEX)}:
        raise Unavailable("Shared link schema unverified")


def _canonical_moscow(url):
    # A strict subset of canonical_link: exact HTTPS origin, entire ASCII
    # path accepted by BOTH existing guards, no trailing slash. The path
    # grammar starts with "/" and excludes controls, queries and fragments.
    if type(url) is not str or len(url) > 4096 or not url.startswith(mosgorsud.BASE):
        return False
    path = url[len(mosgorsud.BASE):]
    return (not path.endswith("/") and shared_link_view._MOS.fullmatch(path) is not None
            and mosgorsud._CARD_PATH.fullmatch(path) is not None)


def _link(owner, url, *, stored=False):
    # Never silently discard a query or accept private extensions on input.
    if not (stored and _canonical_moscow(url)) and canonical_link(url) != url:
        raise ValueError("Noncanonical link")
    # Owner-local sync identifier only, never a court-issued case identity.
    return hashlib.sha256(f"shared-link/1:{owner}:{url}".encode("utf-8")).digest()


def _history(db, owner, *, reading, visit=None):
    # Both scans use the same locked transaction. Sort only the small
    # membership fields, never URLs. Within each ID the grammar is
    # (cleared add, removal)* followed by at most one live add.
    if not db.in_transaction:
        raise Unavailable()
    last = None
    pending = live = False
    for digest, removed, present in db.execute("""
        SELECT link_id, removed, url IS NOT NULL
        FROM shared_link_changes NOT INDEXED WHERE owner=?
        ORDER BY link_id, revision
    """, (owner,)):
        if digest != last:
            if pending:
                raise Unavailable()
            last, live = digest, False
        if live or removed != pending or (removed and present):
            raise Unavailable()
        pending = not removed and not present
        live = present
    if pending:
        raise Unavailable()

    # Scan the primary key in revision order; retain no per-ID map.
    head, urls, size = 0, [], 0
    for rev, digest, url in db.execute("""
        SELECT revision, link_id, url FROM shared_link_changes NOT INDEXED
        WHERE owner=? ORDER BY revision
    """, (owner,)):
        if (type(rev) is not int or rev != head + 1
                or type(digest) is not bytes or len(digest) != 32):
            raise Unavailable()
        head = rev
        if url is not None:
            try:
                if _link(owner, url, stored=True) != digest:
                    raise Unavailable()
            except ValueError:
                raise Unavailable() from None
            if visit is not None:
                visit(rev, digest, url)
            if reading:
                size += len(canonical(url)) + bool(urls)
                if size > MAX_REPLY_BYTES:
                    raise ResponseTooLarge()
                urls.append(url)
    if reading:
        # Exact UTF-8 size of sync.seal's JSON, including reply_to, array
        # delimiters and revision digits. Never return a truncated view.
        empty = {"reply_to": "0"*64, "result": {"revision": head, "links": []}}
        if size + len(canonical(empty)) > MAX_REPLY_BYTES:
            raise ResponseTooLarge()
        urls.sort()
    return head, urls


# Lab only: one generation per owner and device role in a shared Storage
# object. SQLite BEGIN IMMEDIATE orders issuance against transaction commit.
# No strong references to keys, tokens or handlers from this index.
_CHANNEL_SECONDS = 900
_generation_lock = Lock()


class _Generation:
    pass


class SharedLinks:
    def __init__(self, authority, *, enabled=False):
        if enabled is not True or not isinstance(authority, MobileAuthority):
            raise Unavailable("Shared links disabled")
        self._authority = authority
        with _generation_lock:
            store = authority.accounts.st
            if not hasattr(store, "_link_generations"):
                store._link_generations = WeakValueDictionary()
            self._generations = store._link_generations
        with authority._transaction() as db:
            _verify_schema(db, initialize=True)
            if db.execute("PRAGMA main.foreign_key_check(shared_link_changes)").fetchone():
                raise Unavailable()

    def _owner(self, token, device):
        auth = self._authority
        if type(token) is not str or type(device) is not str:
            raise Unavailable()
        if token.startswith("pm2_"):
            identity = auth.authorize_locked(token, device)
            return identity.account_id, identity.access_until
        try:
            row = auth.accounts.desktop_payment_owner(token, device)
        except AuthError:
            raise Unavailable() from None
        now = auth.accounts.now()
        if not row or min(row["lease_until"], row["expires_at"]) <= now:
            raise Unavailable()
        paid = auth._paid_until(row["firm_id"], now)
        return row["account_id"], min(paid, row["lease_until"], row["expires_at"])

    def _channel_handler(self):
        # A lab subclass may scope a read continuation to this exact channel.
        return self._apply

    def channel(self, token, device):
        """Lab-only trusted bootstrap. No keys or credentials written to disk."""
        key = secrets.token_bytes(32)
        handle = self._channel_handler()
        generation = _Generation()
        with self._authority._transaction() as db:
            _verify_schema(db)
            bound_owner, until = self._owner(token, device)
            # The closure binds the exact session/device. Replacing a phone
            # never retires the PC or vice versa, even with identical IDs.
            slot = (bound_owner, token.startswith("pm2_"))
            deadline = monotonic() + _CHANNEL_SECONDS
            with _generation_lock:
                # A failed issuance commit also retires the old handle.
                self._generations[slot] = generation

        def current():
            with _generation_lock:
                return (self._generations.get(slot) is generation
                        and monotonic() < deadline)

        def check():
            if not current() or self._authority.accounts.now() >= until:
                raise Unavailable()

        def exchange(packet, *, finish=None):
            check()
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
                _verify_schema(db)
                check()
                owner, _ = self._owner(token, device)
                if owner != bound_owner:
                    raise Unavailable()
                result = handle(db, owner, request)
                response = sync.seal(key, {
                    "reply_to": hashlib.sha256(packet.encode("ascii")).hexdigest(),
                    "result": result,
                })
                # Base64 of a 12-byte nonce, plaintext and 16-byte GCM tag.
                if len(response) > 4 * ((MAX_REPLY_BYTES + 28 + 2) // 3):
                    raise ResponseTooLarge()
                # Only the trusted in-process adapter supplies finish. Sign
                # before COMMIT so a failed/expired reply rolls back the edit.
                if finish is not None:
                    response = finish(response)
                if self._owner(token, device)[0] != owner:
                    raise Unavailable()
                check()
            # Logout, transfer or replacement can win immediately after
            # COMMIT. A denied delivery is not evidence that the edit failed.
            with self._authority._transaction():
                check()
                if self._owner(token, device)[0] != bound_owner:
                    raise Unavailable()
            check()
            return response

        exchange.current = current
        exchange.check = check
        check()
        return key, exchange

    @staticmethod
    def _apply(db, owner, request):
        # Fixed arrays only. No object fields, duplicate keys or opaque metadata.
        if type(request) is not list:
            raise ValueError("Invalid request")
        if request == ["read"]:
            head, links = _history(db, owner, reading=True)
            return {"revision": head, "links": links}

        if len(request) != 3:
            raise ValueError("Invalid change")
        op, base, url = request
        if op not in ("add", "remove") or type(base) is not int or not 0 <= base < 2**63-1:
            raise ValueError("Invalid change")
        link_id = _link(owner, url)
        removed = op == "remove"
        head, _ = _history(db, owner, reading=False)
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
        before = db.total_changes
        if removed:
            # Drop the old URL. Keep only the receipt and deletion marker.
            db.execute("UPDATE shared_link_changes SET url=NULL WHERE owner=? AND revision=?",
                       (owner, live["revision"]))
        db.execute("INSERT INTO shared_link_changes(owner,revision,link_id,removed,url) "
                   "VALUES(?,?,?,?,?)", (owner, revision, link_id, removed, None if removed else url))
        # A trigger can silently ignore a write without raising IntegrityError.
        if db.total_changes - before != 1 + int(removed):
            raise Unavailable()
        return {"accepted": revision}
