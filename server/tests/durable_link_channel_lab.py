"""Synthetic-only SQLite generation fence. No route, migration or persisted keys."""
import base64
import hashlib
import re
import secrets
import sqlite3
from time import monotonic

from cryptography.exceptions import InvalidTag
from courtmon import sync
from admincenter.mobile_authority import Unavailable, _normalize_sql
from admincenter.shared_link_sync import SharedLinks, Conflict, ResponseTooLarge, MAX_REPLY_BYTES, _verify_schema

_CHANNEL_SECONDS = 900
_NONCE_SECONDS = 60
_HEX = re.compile(r"[0-9a-f]{64}")
_TABLE = """CREATE TABLE lab_link_generation(
    owner INTEGER NOT NULL REFERENCES personal_accounts(id) ON DELETE CASCADE,
    role INTEGER NOT NULL CHECK(role IN (0,1)),
    generation BLOB NOT NULL CHECK(typeof(generation)='blob' AND length(generation)=32),
    session_digest BLOB NOT NULL CHECK(typeof(session_digest)='blob' AND length(session_digest)=32),
    device_digest BLOB NOT NULL CHECK(typeof(device_digest)='blob' AND length(device_digest)=32),
    issued INTEGER NOT NULL CHECK(typeof(issued)='integer' AND issued>0),
    expires INTEGER NOT NULL CHECK(typeof(expires)='integer' AND expires>issued AND expires<=issued+900),
    nonce_digest BLOB,
    nonce_issued INTEGER,
    CHECK((nonce_digest IS NULL AND nonce_issued IS NULL) OR
          (typeof(nonce_digest)='blob' AND length(nonce_digest)=32 AND
           typeof(nonce_issued)='integer' AND nonce_issued>=issued AND nonce_issued<expires)),
    PRIMARY KEY(owner,role)
) WITHOUT ROWID"""
_INDEX = "CREATE INDEX lab_link_generation_expiry ON lab_link_generation(expires,owner,role)"


def _digest(kind, value):
    return hashlib.sha256(("lab-link-generation/1:"+kind+":"+value).encode("ascii")).digest()


def _schema(db, initialize=False):
    if (not db.in_transaction or db.execute("PRAGMA foreign_keys").fetchone()[0] != 1
            or db.execute("PRAGMA ignore_check_constraints").fetchone()[0]
            or db.execute("SELECT 1 FROM sqlite_temp_master WHERE name COLLATE NOCASE "
                          "IN ('lab_link_generation','lab_link_generation_expiry')").fetchone()):
        raise Unavailable()
    rows = db.execute("SELECT type,name,sql FROM main.sqlite_master WHERE name COLLATE NOCASE "
                      "IN ('lab_link_generation','lab_link_generation_expiry') OR "
                      "tbl_name='lab_link_generation' COLLATE NOCASE").fetchall()
    if not rows and initialize:
        db.execute(_TABLE)
        db.execute(_INDEX)
        return _schema(db)
    actual = {(kind, name): _normalize_sql(sql) for kind, name, sql in rows}
    if actual != {("table", "lab_link_generation"): _normalize_sql(_TABLE),
                  ("index", "lab_link_generation_expiry"): _normalize_sql(_INDEX)}:
        raise Unavailable()
    if db.execute("PRAGMA main.foreign_key_check(lab_link_generation)").fetchone():
        raise Unavailable()


class DurableLinkLab(SharedLinks):
    """A lab-only in-process bootstrap of disposable memory keys. Independent
    Storage objects sharing one SQLite database see one authoritative generation.
    Caller must use trusted lab authentication; no remote proof/bootstrap route.
    """
    def __init__(self, authority, *, enabled=False):
        super().__init__(authority, enabled=enabled)
        with authority._transaction() as db:
            _schema(db, initialize=True)

    def _admit_operation(self, role, request):
        # Lab extension point; existing generic operation policy is unchanged.
        pass

    def channel(self, token, device):
        # Random authority marker, stored only by digest. Never persist AES key.
        generation = _digest("generation", secrets.token_hex(32))
        key = secrets.token_bytes(32)
        handle = self._channel_handler()
        authority = self._authority
        with authority._transaction() as db:
            _schema(db)
            _verify_schema(db)
            owner, until = self._owner(token, device)
            role = int(token.startswith("pm2_"))
            session = _digest("session", token)
            device_hash = _digest("device", device)
            issued = authority.accounts.now()
            expires = min(until, issued + _CHANNEL_SECONDS)
            if not 0 < issued < expires < 2**63:
                raise Unavailable()
            # Bound cleanup of expired rows; the expiry index bounds selection.
            db.execute("DELETE FROM lab_link_generation WHERE (owner,role) IN "
                       "(SELECT owner,role FROM lab_link_generation WHERE expires<=? "
                       "ORDER BY expires,owner,role LIMIT 16)", (issued,))
            db.execute("""INSERT INTO lab_link_generation(owner,role,generation,session_digest,device_digest,issued,expires)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner,role) DO UPDATE SET
                generation=excluded.generation,session_digest=excluded.session_digest,device_digest=excluded.device_digest,
                issued=excluded.issued,expires=excluded.expires,nonce_digest=NULL,nonce_issued=NULL""",
                       (owner, role, generation, session, device_hash, issued, expires))
        return self._bound_handle(token, device, owner, role, generation, session,
                                  device_hash, issued, expires, key, handle)

    def _bound_handle(self, token, device, owner, role, generation, session,
                      device_hash, issued, expires, key, handle, *, response_key=None,
                      verify_bound=None):
        """Internal closure reuse only after caller atomically issues exact generation.
        The trusted lab retains the single-key API; proof transport supplies
        directional keys and an additional persistent fingerprint check.
        """
        authority = self._authority
        deadline = monotonic() + max(0, min(expires - issued, expires - authority.accounts.now()))
        response_key = key if response_key is None else response_key

        def admit(db):
            _schema(db)
            _verify_schema(db)
            current, until_now = self._owner(token, device)
            now = authority.accounts.now()
            if current != owner or not issued <= now < min(expires, until_now) or monotonic() >= deadline:
                raise Unavailable()
            row = db.execute("SELECT generation,session_digest,device_digest,issued,expires,nonce_digest,nonce_issued "
                             "FROM lab_link_generation WHERE owner=? AND role=?", (owner, role)).fetchone()
            if row is None or tuple(row[:5]) != (generation, session, device_hash, issued, expires):
                raise Unavailable()
            if ((row[5] is None) != (row[6] is None) or
                    (row[5] is not None and (type(row[5]) is not bytes or len(row[5]) != 32 or
                     type(row[6]) is not int or not issued <= row[6] < expires))):
                raise Unavailable()
            if verify_bound is not None:
                verify_bound(db)
            return now, row

        def challenge():
            nonce = secrets.token_hex(32)
            with authority._transaction() as db:
                now, _ = admit(db)
                db.execute("UPDATE lab_link_generation SET nonce_digest=?,nonce_issued=? WHERE owner=? AND role=?",
                           (_digest("nonce", nonce), now, owner, role))
            # Cross-process replacement after commit fences even this issued nonce.
            return nonce

        def exchange(packet, *, finish=None):
            # Encrypted payload binds nonce and existing operation. Malformed input
            # cannot consume someone else's nonce; no untrusted hook or network.
            try:
                if type(packet) is not str or not 1 <= len(packet) <= 8192:
                    raise ValueError()
                if base64.b64encode(base64.b64decode(packet, validate=True)).decode("ascii") != packet:
                    raise ValueError()
                payload = sync.unseal(key, packet)
                if type(payload) is not list or len(payload) != 2 or type(payload[0]) is not str or not _HEX.fullmatch(payload[0]):
                    raise ValueError()
                nonce, request = payload
            except (InvalidTag, ValueError, RecursionError):
                raise Unavailable() from None
            # Persist nonce consumption BEFORE the operation; a later rollback,
            # crash or lost response cannot make that same packet admissible.
            with authority._transaction() as db:
                now, row = admit(db)
                if row[5] != _digest("nonce", nonce) or not 0 <= now-row[6] < _NONCE_SECONDS:
                    raise Conflict("Fresh challenge required")
                db.execute("UPDATE lab_link_generation SET nonce_digest=NULL,nonce_issued=NULL WHERE owner=? AND role=?",
                           (owner, role))
            with authority._transaction() as db:
                now, _ = admit(db)
                if not 0 <= now-row[6] < _NONCE_SECONDS:
                    raise Conflict("Expired request")
                self._admit_operation(role, request)
                result = handle(db, owner, request)
                response = sync.seal(response_key, {"reply_to": hashlib.sha256(packet.encode("ascii")).hexdigest(), "result": result})
                if len(response) > 4*((MAX_REPLY_BYTES+28+2)//3):
                    raise ResponseTooLarge()
                if finish is not None:
                    response = finish(response)
                now, _ = admit(db)
                if not 0 <= now-row[6] < _NONCE_SECONDS:
                    raise Conflict("Expired request")
            # Never mistake post-commit denial for rollback. Final local check
            # only: later remote receipt cannot be guaranteed or retracted.
            with authority._transaction() as db:
                now, _ = admit(db)
                if not 0 <= now-row[6] < _NONCE_SECONDS:
                    raise Conflict("Expired request")
            return response

        # Compatibility evidence for the PoP lab: never approximate current
        # from a local handle or token prefix. Read the same durable row and
        # actual authority (including verify_bound) in its own transaction.
        def check():
            with authority._transaction() as db:
                admit(db)

        def current():
            try:
                check()
                return True
            except (Unavailable, sqlite3.Error, OSError):
                return False

        exchange.check = check
        exchange.current = current
        return key, challenge, exchange
