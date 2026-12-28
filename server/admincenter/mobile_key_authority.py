"""Dormant key-bound independent phone authority. No routes or startup migration.

Only trusted synthetic callers may opt in. Legacy bearer-only authority remains
separate and cannot be silently rebound. No case relay or payment authority.
"""
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
import secrets

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .accounts import AuthError, _token
from .keys import canonical
from .mobile_authority import MobileIdentity, Unavailable, ReplacementRequired, PAIR_TTL, SESSION_TTL, _PAIR, _MOBILE, _digest, _normalize_sql
from . import mobile_status as status
from . import mobile_cabinet_wire as cabinet
import base64

REQUEST_TTL = 60
REQUEST_LIMIT = 30
PAIR_LIMIT = 10
_HEX = re.compile(r"[0-9a-f]{64}")
_SCOPES = frozenset(("status", "logout"))
_SCHEMA = {
    "mobile_key_pairing": """CREATE TABLE mobile_key_pairing (
        account_id INTEGER PRIMARY KEY REFERENCES personal_accounts(id) ON DELETE CASCADE,
        offer_hash TEXT NOT NULL UNIQUE,
        web_session_hash TEXT NOT NULL REFERENCES account_sessions(token_hash) ON DELETE CASCADE,
        device_id TEXT NOT NULL,
        expected_token_hash TEXT,
        replace_allowed INTEGER NOT NULL CHECK(replace_allowed IN (0,1)),
        claim_nonce_hash TEXT NOT NULL,
        issued_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL CHECK(expires_at=issued_at+300),
        public_key BLOB,
        fingerprint TEXT,
        completion_nonce_hash TEXT,
        confirmed INTEGER NOT NULL DEFAULT 0 CHECK(confirmed IN (0,1)),
        CHECK((public_key IS NULL AND fingerprint IS NULL AND completion_nonce_hash IS NULL AND confirmed=0)
          OR (typeof(public_key)='blob' AND length(public_key)=32 AND fingerprint IS NOT NULL AND completion_nonce_hash IS NOT NULL))
    )""",
    "mobile_key_sessions": """CREATE TABLE mobile_key_sessions (
        account_id INTEGER PRIMARY KEY REFERENCES personal_accounts(id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL UNIQUE,
        device_id TEXT NOT NULL,
        public_key BLOB NOT NULL CHECK(typeof(public_key)='blob' AND length(public_key)=32),
        fingerprint TEXT NOT NULL,
        expires_at INTEGER NOT NULL
    )""",
    "mobile_key_requests": """CREATE TABLE mobile_key_requests (
        account_id INTEGER PRIMARY KEY REFERENCES mobile_key_sessions(account_id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL,
        scope TEXT NOT NULL CHECK(scope IN ('status','logout')),
        payload_digest TEXT NOT NULL,
        nonce_hash TEXT NOT NULL,
        issued INTEGER NOT NULL,
        expires INTEGER NOT NULL CHECK(expires>issued AND expires<=issued+60)
    )""",
    "mobile_key_password_reset": """CREATE TRIGGER mobile_key_password_reset
        AFTER UPDATE OF password_hash ON personal_accounts
        WHEN NEW.password_hash IS NOT OLD.password_hash
        BEGIN
            DELETE FROM mobile_key_pairing WHERE account_id=NEW.id;
            DELETE FROM mobile_key_sessions WHERE account_id=NEW.id;
        END""",
}
_TABLES = tuple(k for k in _SCHEMA if k != "mobile_key_password_reset")
_CABINET_SCHEMA = dict(_SCHEMA)
_CABINET_SCHEMA["mobile_key_requests"] = _SCHEMA["mobile_key_requests"].replace(
    "('status','logout')", "('status','logout','cabinet')")
_CABINET_SCOPES = _SCOPES | {"cabinet"}


def _deny():
    raise Unavailable("Key-bound mobile authority unavailable")


def _hash(raw):
    return hashlib.sha256(raw).hexdigest()


def _hex(value):
    if type(value) is not str or not _HEX.fullmatch(value):
        _deny()
    return value


def _nonce_hash(value):
    return _hash(b"courtmon-phone-key-nonce/1\0" + _hex(value).encode("ascii"))


def _public(value):
    if type(value) is not bytes or len(value) != 32:
        _deny()
    try:
        return Ed25519PublicKey.from_public_bytes(value), _hash(value)
    except ValueError:
        _deny()


def _verify(public, signature, message):
    if type(signature) is not bytes or len(signature) != 64:
        _deny()
    try:
        public.verify(signature, message)
    except (InvalidSignature, ValueError):
        _deny()


def _device(value):
    from .accounts import Accounts
    try:
        return Accounts.validate_install_id(value)
    except AuthError:
        _deny()


def _payload(scope, payload, *, cabinet_enabled=False):
    if type(scope) is not str or scope not in (_CABINET_SCOPES if cabinet_enabled else _SCOPES) or type(payload) is not bytes or len(payload) > 4096:
        _deny()
    if scope == "logout" and payload != b"":
        _deny()
    if scope in ("status", "cabinet"):
        try:
            body = json.loads(payload.decode("utf-8"))
            if type(body) is not dict or set(body) != {"nonce","key_id"} or canonical(body) != payload:
                _deny()
            status._nonce(body["nonce"]); status._key_id(body["key_id"])
        except (ValueError,TypeError,UnicodeError,RecursionError):
            _deny()
    return _hash(payload)


def status_payload(nonce, key_id):
    return canonical({"nonce": status._nonce(nonce), "key_id": status._key_id(key_id)})


def cabinet_payload(nonce, key_id):
    """Canonical cabinet request body; the proof transcript binds scope separately."""
    return status_payload(nonce,key_id)


def pair_message(stage, offer, device, nonce, fingerprint, expires):
    """Internal exact transcript for synthetic claim/complete fixtures."""
    if stage not in ("claim", "complete") or type(expires) is not int:
        _deny()
    return b"courtmon-phone-key-pair/1\0" + canonical({
        "stage": stage, "offer": _digest(offer, _PAIR), "device": _device(device),
        "nonce": _hex(nonce), "fingerprint": _hex(fingerprint), "expires": expires,
    })


@dataclass(frozen=True, repr=False)
class CabinetSigningAuthority:
    """Explicit trusted local configuration; no caller-selected cabinet signer.
    No default key loader or production configuration. Purpose-specific pins.
    """
    status_key_id: str
    status_public_key: bytes
    cabinet_key_id: str
    cabinet_public_key: bytes
    cabinet_signer: object

    def __post_init__(self):
        status._key_id(self.status_key_id)
        status._key_id(self.cabinet_key_id)
        _public(self.status_public_key)
        _public(self.cabinet_public_key)
        if (self.status_key_id == self.cabinet_key_id or
                self.status_public_key == self.cabinet_public_key or
                not callable(self.cabinet_signer)):
            _deny()

    def sign_cabinet(self, message):
        signature = self.cabinet_signer(message)
        _verify(_public(self.cabinet_public_key)[0],signature,message)
        return signature

    def verify_status(self, message, signature):
        _verify(_public(self.status_public_key)[0],signature,message)


class MobileKeyAuthority:
    def __init__(self, accounts, *, enabled=False, cabinet_enabled=False, cabinet_signing=None):
        if (enabled is not True or type(cabinet_enabled) is not bool
            or (cabinet_enabled and type(cabinet_signing) is not CabinetSigningAuthority)
            or (not cabinet_enabled and cabinet_signing is not None)):
            _deny()
        self.accounts = accounts
        self.cabinet_enabled = cabinet_enabled
        self.cabinet_signing = cabinet_signing
        self._schema = _CABINET_SCHEMA if cabinet_enabled else _SCHEMA
        with self._transaction() as db:
            rows = db.execute("SELECT name FROM main.sqlite_master WHERE name IN (?,?,?,?)", tuple(_SCHEMA)).fetchall()
            if not rows:
                for ddl in self._schema.values():
                    db.execute(ddl)
            else:
                actual = db.execute("SELECT sql FROM main.sqlite_master WHERE type='table' AND name='mobile_key_requests'").fetchone()
                if actual and _normalize_sql(actual["sql"]) == _normalize_sql(_CABINET_SCHEMA["mobile_key_requests"]):
                    # Read exact expanded schema even after disabling cabinet.
                    # Disabled instances still reject cabinet scope/issuance.
                    self._schema = _CABINET_SCHEMA
                elif cabinet_enabled and actual and _normalize_sql(actual["sql"]) == _normalize_sql(_SCHEMA["mobile_key_requests"]):
                    self._schema_locked(db, expected_schema=_SCHEMA)
                    # Preserve every pending challenge; no data migration or reset.
                    if db.execute("SELECT 1 FROM main.sqlite_master WHERE name COLLATE NOCASE='mobile_key_requests_old' UNION ALL SELECT 1 FROM sqlite_temp_master WHERE name COLLATE NOCASE='mobile_key_requests_old'").fetchone():
                        _deny()
                    if db.execute("""SELECT 1 FROM main.sqlite_master
                        WHERE name COLLATE NOCASE<>'mobile_key_requests'
                        AND (tbl_name COLLATE NOCASE='mobile_key_requests'
                             OR lower(coalesce(sql,'')) LIKE '%mobile_key_requests%')""").fetchone():
                        _deny()
                    before = db.execute("SELECT COUNT(*) FROM main.mobile_key_requests").fetchone()[0]
                    db.execute("ALTER TABLE main.mobile_key_requests RENAME TO mobile_key_requests_old")
                    db.execute(self._schema["mobile_key_requests"])
                    db.execute("INSERT INTO main.mobile_key_requests SELECT * FROM main.mobile_key_requests_old")
                    if db.execute("SELECT COUNT(*) FROM main.mobile_key_requests").fetchone()[0] != before:
                        _deny()
                    db.execute("DROP TABLE main.mobile_key_requests_old")
            self._schema_locked(db)

    @property
    def db(self):
        return self.accounts.db

    @contextmanager
    def _transaction(self):
        db = self.db
        if db.in_transaction or db.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            _deny()
        db.execute("BEGIN IMMEDIATE")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise

    def _schema_locked(self, db, *, expected_schema=None):
        expected_schema = self._schema if expected_schema is None else expected_schema
        if (not db.in_transaction or db.execute("PRAGMA ignore_check_constraints").fetchone()[0]
                or db.execute("SELECT 1 FROM sqlite_temp_master WHERE name COLLATE NOCASE IN (?,?,?,?)", tuple(_SCHEMA)).fetchone()):
            _deny()
        rows = db.execute("SELECT type,name,sql FROM main.sqlite_master WHERE name COLLATE NOCASE IN (?,?,?,?)", tuple(_SCHEMA))
        actual = {(r["type"], r["name"]): _normalize_sql(r["sql"]) for r in rows}
        expected = {("table" if k in _TABLES else "trigger", k): _normalize_sql(v) for k,v in expected_schema.items()}
        if actual != expected:
            _deny()
        for table in _TABLES:
            if db.execute("PRAGMA main.foreign_key_check("+table+")").fetchone():
                _deny()

    def _owner(self, web):
        row = self.accounts.session(web)
        if not row:
            _deny()
        return row

    def _paid_until(self, firm, now):
        result = self.accounts.st.personal_entitlement(firm, datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
        end = result["effective_until"]
        kind = result["subscription_kind"]
        if result["active"] is not True:
            _deny()
        if kind == "complimentary":
            # Current canonical owner authority has no subscription end. This
            # is a short internal admission bound, not an unlimited phone
            # credential or data grant. Status remains <=60s and is rechecked
            # against the same finite device session on every proved request.
            if end is not None:
                _deny()
            return now + 15 * 60
        if kind not in ("trial", "paid") or end is None:
            _deny()
        until = int(end.replace(tzinfo=timezone.utc).timestamp())
        if until <= now:
            _deny()
        return until

    def _legacy_absent(self, db, owner):
        # No implicit migration or deletion of old bearer-only slots/offers.
        for table in ("mobile_authority_sessions", "mobile_authority_pairing"):
            if db.execute("SELECT 1 FROM main.sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                if db.execute("SELECT 1 FROM main."+table+" WHERE account_id=?", (owner,)).fetchone():
                    _deny()

    def _current(self, db, owner):
        return db.execute("SELECT * FROM mobile_key_sessions WHERE account_id=?", (owner,)).fetchone()

    def _check_replacement(self, row, current, now, fingerprint=None):
        if (current["token_hash"] if current else None) != row["expected_token_hash"]:
            _deny()
        if current and current["expires_at"] > now:
            changed = current["device_id"] != row["device_id"] or (fingerprint is not None and current["fingerprint"] != fingerprint)
            if changed and not row["replace_allowed"]:
                raise ReplacementRequired("Explicit keyed phone replacement required")

    def begin_pair(self, web, device, *, consent, replace=False):
        device = _device(device)
        if consent is not True or type(replace) is not bool:
            _deny()
        with self._transaction() as db:
            self._schema_locked(db)
            owner = self._owner(web)
            now = self.accounts.now()
            self._paid_until(owner["firm_id"], now)
            self._legacy_absent(db, owner["id"])
            current = self._current(db, owner["id"])
            if current and current["expires_at"] > now and current["device_id"] != device and not replace:
                raise ReplacementRequired("Explicit keyed phone replacement required")
            if not self.accounts._bump("mobile-key-pair:"+str(owner["id"]), PAIR_LIMIT, now):
                _deny()
            offer, nonce = "mp2_" + secrets.token_urlsafe(32), secrets.token_hex(32)
            expires = now + PAIR_TTL
            db.execute("DELETE FROM mobile_key_pairing WHERE account_id=?", (owner["id"],))
            db.execute("""INSERT INTO mobile_key_pairing(account_id,offer_hash,web_session_hash,device_id,
                expected_token_hash,replace_allowed,claim_nonce_hash,issued_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?)""",
                (owner["id"], _digest(offer,_PAIR), _token(web), device,
                 current["token_hash"] if current else None, int(replace), _nonce_hash(nonce), now, expires))
            return {"pairing_token": offer, "device_id": device, "nonce": nonce, "expires_at": expires}

    def _offer(self, db, offer, device):
        self._schema_locked(db)
        now = self.accounts.now()
        row = db.execute("""SELECT p.*,a.firm_id FROM mobile_key_pairing p
            JOIN personal_accounts a ON a.id=p.account_id
            JOIN account_sessions s ON s.token_hash=p.web_session_hash AND s.account_id=p.account_id
            WHERE p.offer_hash=? AND p.device_id=? AND p.issued_at<=? AND p.expires_at>?
            AND s.kind='web' AND s.revoked_at IS NULL AND s.expires_at>?""",
            (_digest(offer,_PAIR), _device(device), now, now, now)).fetchone()
        if not row:
            _deny()
        self._paid_until(row["firm_id"], now)
        self._legacy_absent(db, row["account_id"])
        self._check_replacement(row, self._current(db,row["account_id"]), now, row["fingerprint"])
        return row, now

    def claim_pair(self, offer, device, public_key, nonce, signature):
        public, fingerprint = _public(public_key)
        with self._transaction() as db:
            row, now = self._offer(db,offer,device)
            if row["public_key"] is not None or row["claim_nonce_hash"] != _nonce_hash(nonce):
                _deny()
            self._check_replacement(row,self._current(db,row["account_id"]),now,fingerprint)
            _verify(public,signature,pair_message("claim",offer,device,nonce,fingerprint,row["expires_at"]))
            # Recheck the same offer/time at the commit boundary.
            self._offer(db,offer,device)
            completion = secrets.token_hex(32)
            db.execute("UPDATE mobile_key_pairing SET public_key=?,fingerprint=?,completion_nonce_hash=? WHERE account_id=?",
                       (public_key,fingerprint,_nonce_hash(completion),row["account_id"]))
            return {"fingerprint": fingerprint, "completion_nonce": completion, "expires_at": row["expires_at"]}

    def confirm_pair(self, web, offer, device, fingerprint, *, consent):
        if consent is not True:
            _deny()
        fingerprint = _hex(fingerprint)
        with self._transaction() as db:
            row, _ = self._offer(db,offer,device)
            owner = self._owner(web)
            if (owner["id"] != row["account_id"] or _token(web) != row["web_session_hash"]
                    or row["fingerprint"] != fingerprint or row["confirmed"] != 0):
                _deny()
            db.execute("UPDATE mobile_key_pairing SET confirmed=1 WHERE account_id=?", (owner["id"],))
            # The owner sees the claimed fingerprint, never a phone grant.
            return {"confirmed": True, "fingerprint": fingerprint}

    def complete_pair(self, offer, device, nonce, signature):
        with self._transaction() as db:
            row, now = self._offer(db,offer,device)
            if row["confirmed"] != 1 or row["completion_nonce_hash"] != _nonce_hash(nonce):
                _deny()
            public, fingerprint = _public(row["public_key"])
            if fingerprint != row["fingerprint"]:
                _deny()
            _verify(public,signature,pair_message("complete",offer,device,nonce,fingerprint,row["expires_at"]))
            _, now = self._offer(db,offer,device)
            raw = "pm2_" + secrets.token_urlsafe(32)
            until = now + SESSION_TTL
            db.execute("DELETE FROM mobile_key_sessions WHERE account_id=?", (row["account_id"],))
            db.execute("INSERT INTO mobile_key_sessions(account_id,token_hash,device_id,public_key,fingerprint,expires_at) VALUES(?,?,?,?,?,?)",
                       (row["account_id"],_digest(raw,_MOBILE),row["device_id"],row["public_key"],fingerprint,until))
            db.execute("DELETE FROM mobile_key_pairing WHERE account_id=?", (row["account_id"],))
            return {"token": raw, "device_id": row["device_id"], "expires_at": until}

    def _session(self, db, raw, device, scope):
        self._schema_locked(db)
        if scope not in (_CABINET_SCOPES if self.cabinet_enabled else _SCOPES):
            _deny()
        now = self.accounts.now()
        row = db.execute("""SELECT m.*,a.firm_id FROM mobile_key_sessions m
            JOIN personal_accounts a ON a.id=m.account_id WHERE m.token_hash=? AND m.device_id=?""",
            (_digest(raw,_MOBILE),_device(device))).fetchone()
        if not row:
            _deny()
        self._legacy_absent(db,row["account_id"])
        public,fingerprint = _public(row["public_key"])
        if fingerprint != row["fingerprint"]:
            _deny()
        # A proved logout is allowed to remove its own expired/unpaid slot.
        until = row["expires_at"] if scope=="logout" else min(row["expires_at"], self._paid_until(row["firm_id"],now))
        if scope in ("status","cabinet") and until<=now:
            _deny()
        return row,public,now,until

    @staticmethod
    def _request_message(row, scope, digest, nonce, issued, expires):
        return b"courtmon-phone-key-request/1\0" + canonical({
            "account": _hash(b"courtmon-phone-account/1\0"+canonical([row["account_id"],row["firm_id"],row["token_hash"]])),
            "session": row["token_hash"], "device": row["device_id"], "fingerprint": row["fingerprint"],
            "scope": scope, "payload_digest": digest, "nonce": nonce, "issued": issued, "expires": expires,
        })

    def request_challenge(self, raw, device, scope, payload):
        digest = _payload(scope,payload,cabinet_enabled=self.cabinet_enabled)
        if self.cabinet_signing is not None and scope in ("status","cabinet"):
            expected = (self.cabinet_signing.cabinet_key_id if scope=="cabinet"
                        else self.cabinet_signing.status_key_id)
            if json.loads(payload.decode("utf-8"))["key_id"] != expected:
                _deny()
        with self._transaction() as db:
            row,_,now,until = self._session(db,raw,device,scope)
            prior = db.execute("SELECT expires FROM mobile_key_requests WHERE account_id=?", (row["account_id"],)).fetchone()
            if prior and prior["expires"] > now:
                _deny()  # a bearer alone cannot rotate/invalidate an outstanding challenge
            if scope in ("status","cabinet") and not self.accounts._bump("mobile-key-request:"+str(row["account_id"]),REQUEST_LIMIT,now):
                _deny()
            nonce = secrets.token_hex(32)
            expires = now+REQUEST_TTL if scope=="logout" else min(now+REQUEST_TTL,until)
            if expires<=now:
                _deny()
            db.execute("DELETE FROM mobile_key_requests WHERE account_id=?", (row["account_id"],))
            db.execute("INSERT INTO mobile_key_requests VALUES(?,?,?,?,?,?,?)",
                       (row["account_id"],row["token_hash"],scope,digest,_nonce_hash(nonce),now,expires))
            return {"nonce":nonce,"transcript":self._request_message(row,scope,digest,nonce,now,expires),"expires_at":expires}

    def _admit_locked(self, db, raw, device, scope, payload, nonce, signature):
        digest = _payload(scope,payload,cabinet_enabled=self.cabinet_enabled)
        row,public,now,until = self._session(db,raw,device,scope)
        req = db.execute("SELECT * FROM mobile_key_requests WHERE account_id=?", (row["account_id"],)).fetchone()
        if (not req or req["token_hash"] != row["token_hash"] or req["scope"] != scope
                or req["payload_digest"] != digest or req["nonce_hash"] != _nonce_hash(nonce)
                or not req["issued"] <= now < req["expires"] or req["expires"] > req["issued"]+REQUEST_TTL):
            _deny()
        _verify(public,signature,self._request_message(row,scope,digest,nonce,req["issued"],req["expires"]))
        _,_,now,until = self._session(db,raw,device,scope)
        if not req["issued"]<=now<req["expires"]:
            _deny()
        db.execute("DELETE FROM mobile_key_requests WHERE account_id=?", (row["account_id"],))
        return MobileIdentity(row["account_id"],row["firm_id"],row["device_id"],until)

    def issue_status(self, raw, device, nonce, signature, status_nonce, *, key_id, signer):
        payload = status_payload(status_nonce,key_id)
        if self.cabinet_signing is not None and key_id != self.cabinet_signing.status_key_id:
            _deny()
        result = None
        with self._transaction() as db:
            identity = self._admit_locked(db,raw,device,"status",payload,nonce,signature)
            now = self.accounts.now()
            end = min(now+status.STATUS_TTL,identity.access_until)
            if 0 < now < end <= status.MAX_TIME and callable(signer):
                body = {"v":1,"audience":status.AUDIENCE,"key_id":key_id,"device_id":device,
                        "grant_tag":status._grant_tag(raw),"nonce":status_nonce,"checked_at":now,"access_until":end}
                try:
                    import base64
                    message = canonical(body)
                    sig = signer(message)
                    if self.cabinet_signing is not None:
                        self.cabinet_signing.verify_status(message,sig)
                    if type(sig) is bytes and len(sig)==64 and now<=self.accounts.now()<end:
                        result = {"payload":body,"sig":base64.b64encode(sig).decode("ascii")}
                except Exception:
                    result = None
            # Commit consumed proof even if signing failed. Never revive that nonce.
        if result is None:
            _deny()
        return result

    def issue_cabinet(self, raw, device, nonce, signature, status_nonce):
        """Dormant cabinet response. No route or default signer."""
        if not self.cabinet_enabled or self.cabinet_signing is None:
            _deny()
        key_id = self.cabinet_signing.cabinet_key_id
        payload = cabinet_payload(status_nonce,key_id)
        result = None
        with self._transaction() as db:
            identity = self._admit_locked(db,raw,device,"cabinet",payload,nonce,signature)
            # Proof already consumed; never restore it on signing failure.
            try:
                now = self.accounts.now()
                current = self.accounts.st.personal_entitlement(
                    identity.firm_id, datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
                kind = current["subscription_kind"]
                account = db.execute("SELECT email FROM personal_accounts WHERE id=? AND firm_id=?",
                    (identity.account_id,identity.firm_id)).fetchone()
                end = min(identity.access_until,self._paid_until(identity.firm_id,now))
                display = min(now+status.STATUS_TTL,end)
                if (current["active"] is True and kind in ("trial","paid","complimentary")
                    and account and cabinet._email(account["email"])
                    and 0 < now < display <= end <= cabinet.MAX_TIME):
                    body = {"v":1,"audience":cabinet.AUDIENCE,"key_id":key_id,
                        "device_id":device,"grant_tag":_hash(b"courtmon-phone-cabinet-grant/1\0"+raw.encode("ascii")),
                        "nonce":status_nonce,"email":account["email"],"kind":kind,
                        "checked_at":now,"access_until":end,"display_until":display}
                    sig = self.cabinet_signing.sign_cabinet(cabinet.DOMAIN + canonical(body))
                    if type(sig) is bytes and len(sig)==64 and now<=self.accounts.now()<display:
                        result = {"payload":body,"sig":base64.b64encode(sig).decode("ascii")}
            except Exception:
                result = None
        if result is None:
            _deny()
        return result

    def logout_phone(self, raw, device, nonce, signature):
        with self._transaction() as db:
            identity = self._admit_locked(db,raw,device,"logout",b"",nonce,signature)
            db.execute("DELETE FROM mobile_key_pairing WHERE account_id=?", (identity.account_id,))
            db.execute("DELETE FROM mobile_key_sessions WHERE account_id=?", (identity.account_id,))

    def revoke_phone(self, web, *, consent):
        if consent is not True:
            _deny()
        with self._transaction() as db:
            self._schema_locked(db)
            owner = self._owner(web)
            db.execute("DELETE FROM mobile_key_pairing WHERE account_id=?", (owner["id"],))
            db.execute("DELETE FROM mobile_key_sessions WHERE account_id=?", (owner["id"],))
