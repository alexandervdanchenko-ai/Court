"""Opt-in personal sync credentials, separate from accounts/activation/payment.

Initial protocol: active Windows installation publishes its own encrypted
snapshot. A paired phone may read only that node's latest snapshot. Neither
credential grants desktop access, journal writes or remote commands.
"""
import hashlib
import re
import secrets
from datetime import datetime, timezone

from flask import jsonify, request
from .accounts import AuthError, _token
from .web_auth import bearer_token

TOKEN_RE = re.compile(r"ps1_[A-Za-z0-9_-]{43}")
NODE_RE = re.compile(r"[A-Za-z0-9_-]{3,40}")
SCOPES = frozenset(("desktop_publish", "mobile_read"))
TTL = 30 * 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS personal_relay_tokens (
    token_hash TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
    session_hash TEXT NOT NULL REFERENCES account_sessions(token_hash) ON DELETE CASCADE,
    scope TEXT NOT NULL CHECK(scope IN ('desktop_publish','mobile_read')),
    device_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    expires_at INTEGER NOT NULL,
    UNIQUE(account_id,scope)
);
"""


def digest(raw):
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def namespace(account_id, device_id, scope):
    return "ps-" + digest(f"{account_id}:{device_id}:{scope}")


class PersonalRelay:
    def __init__(self, accounts):
        self.accounts=accounts
        self.db.executescript(SCHEMA)

    @property
    def db(self):
        return self.accounts.db

    def _paid_until(self, firm_id):
        firm=self.accounts.st.firm(firm_id)
        paid=self.accounts.st._parse(firm["paid_until"]) if firm else None
        if not (firm and firm["status"]=="active" and paid
                and not self.accounts.st.payment_review_pending(firm_id)):
            return 0
        return int(paid.replace(tzinfo=timezone.utc).timestamp())

    def _active(self, firm_id, now):
        return self._paid_until(firm_id)>now

    def _owner(self, session, install, require_lease=True):
        row=self.accounts._desktop(session,install)
        now=self.accounts.now()
        if (not row or row["revoked_at"] is not None or row["released_at"] is not None
                or row["expires_at"]<=now
                or (require_lease and (row["lease_until"]<=now or not self._active(row["firm_id"],now)))):
            raise PermissionError()
        return row

    def issue(self, raw, data):
        if set(data)!={"install_id","device_id","node_id","scope","consent"} or data["consent"] is not True:
            raise ValueError("Требуется явное согласие на отдельную синхронизацию.")
        install=self.accounts.validate_install_id(data["install_id"])
        device=self.accounts.validate_install_id(data["device_id"])
        scope=data["scope"]
        node=data["node_id"]
        if (not isinstance(scope,str) or scope not in SCOPES or not isinstance(node,str)
                or not NODE_RE.fullmatch(node)
                or (scope=="desktop_publish")!=(device==install)):
            raise ValueError("Недопустимый тип синхронизации или устройство.")
        session=_token(raw)
        owner=self._owner(session,install)
        if not self.accounts._reserve("personal-relay:issue:"+str(owner["account_id"]),10):
            raise RuntimeError("Слишком много попыток.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            owner=self._owner(session,install)
            identity=namespace(owner["account_id"],install,"desktop_publish")
            # Publishing credential is pinned to one node. Pairing is possible
            # only after it has actually been registered by this authenticated PC.
            old=self.db.execute("SELECT node_id FROM sync_nodes WHERE install_id=? AND firm_id=?",
                                (identity,owner["firm_id"])).fetchone()
            if (old and old["node_id"]!=node) or (scope=="mobile_read" and not old):
                raise ValueError("Узел не зарегистрирован на этом компьютере.")
            if scope=="desktop_publish":
                existing=self.db.execute("SELECT install_id FROM sync_nodes WHERE firm_id=? AND node_id=?",
                                         (owner["firm_id"],node)).fetchone()
                if existing and existing["install_id"]!=identity:
                    raise ValueError("Узел уже принадлежит другой установке.")
            now=self.accounts.now()
            expires=now+TTL
            token="ps1_"+secrets.token_urlsafe(32)
            # One credential per purpose; sequential re-pairing invalidates old token.
            self.db.execute("DELETE FROM personal_relay_tokens WHERE account_id=? AND scope=?",
                            (owner["account_id"],scope))
            self.db.execute("INSERT INTO personal_relay_tokens(token_hash,account_id,session_hash,scope,device_id,node_id,expires_at) "
                            "VALUES(?,?,?,?,?,?,?)",(digest(token),owner["account_id"],session,scope,device,node,expires))
            self.db.commit()
            return {"token":token,"scope":scope,"device_id":device,"node_id":node,"expires_at":expires}
        except BaseException:
            self.db.rollback()
            raise

    def revoke(self, raw, data):
        if set(data)!={"install_id","scope"} or not isinstance(data["scope"],str) or data["scope"] not in SCOPES:
            raise ValueError("Некорректный запрос.")
        install=self.accounts.validate_install_id(data["install_id"])
        session=_token(raw)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            owner=self._owner(session,install,require_lease=False)
            self.db.execute("DELETE FROM personal_relay_tokens WHERE account_id=? AND scope=?",
                            (owner["account_id"],data["scope"]))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def authorize(self, token_hash, device, method, path):
        row=self.db.execute(
            "SELECT r.*,s.expires_at AS session_expires,s.revoked_at,p.released_at,p.lease_until,"
            "p.install_id AS desktop_install_id,a.firm_id "
            "FROM personal_relay_tokens r JOIN account_sessions s ON r.session_hash=s.token_hash "
            "JOIN desktop_permits p ON s.token_hash=p.token_hash "
            "JOIN personal_accounts a ON a.id=r.account_id AND s.account_id=a.id "
            "WHERE r.token_hash=? AND r.device_id=? AND s.kind='desktop'",
            (token_hash,device)).fetchone()
        now=self.accounts.now()
        paid_until=self._paid_until(row["firm_id"]) if row else 0
        if (not row or row["expires_at"]<=now or row["session_expires"]<=now
                or row["revoked_at"] is not None or row["released_at"] is not None
                or paid_until<=now):
            raise PermissionError()
        scope=row["scope"]
        allowed=(("PUT","/api/sync/node"),("POST","/api/sync/snapshot")) if scope=="desktop_publish" else (
            ("GET","/api/sync/snapshot"),)
        if (method,path) not in allowed or (scope=="desktop_publish" and row["lease_until"]<=now):
            raise PermissionError()
        ctx={"firm_id":row["firm_id"],"install_id":namespace(row["account_id"],device,scope),
                "personal_scope":scope,"bound_node":row["node_id"],"device_id":device,
                "token_hash":token_hash}
        if scope=="mobile_read":
            # Only the read-only mobile response needs authorization metadata;
            # never expose desktop session credentials, account id or firm details.
            ctx["access"]={"checked_at":now,"subscription_until":paid_until,
                           "access_until":min(row["expires_at"],row["session_expires"],paid_until)}
        return ctx



def register_personal_relay(app,accounts):
    service=PersonalRelay(accounts)
    app.config["PERSONAL_RELAY"]=service
    # Disabled until explicit operator opt-in, E2EE acceptance and mobile client validation.
    app.config["PERSONAL_RELAY_ENABLED"]=False

    def call(method):
        if not app.config["PERSONAL_RELAY_ENABLED"]:
            return jsonify({"error":"Личная синхронизация пока недоступна."}),404
        request.max_content_length=4096
        data=request.get_json(silent=True)
        if not isinstance(data,dict):
            return jsonify({"error":"Некорректный запрос."}),400
        try:
            return jsonify(method(bearer_token(),data) or {"ok":True})
        except (PermissionError,AuthError):
            return jsonify({"error":"Нет действующего разрешения."}),403
        except ValueError as ex:
            return jsonify({"error":str(ex)}),400
        except RuntimeError as ex:
            return jsonify({"error":str(ex)}),429

    @app.post("/api/account/desktop/sync-token")
    def issue_sync():
        return call(service.issue)

    @app.post("/api/account/desktop/sync-token/revoke")
    def revoke_sync():
        return call(service.revoke)
