"""Authenticated, structured personal diagnostics; no raw logs or attachments.

The account is derived from the session, never from request data or email From.
A ticket for email import is one-use and binds the exact canonical report body.
"""
import hashlib
import hmac
import json
import re
import secrets
import uuid

from flask import jsonify, request
from .accounts import AuthError, _token
from .web_auth import authenticated_token, bearer_token

SCHEMA = """
CREATE TABLE IF NOT EXISTS support_reports (
    id TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
    client_report_id TEXT NOT NULL, payload TEXT NOT NULL,
    channel TEXT NOT NULL CHECK(channel IN ('server','email')),
    received_at INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'new' CHECK(status IN ('new','reviewing','resolved')),
    UNIQUE(account_id,client_report_id)
);
CREATE INDEX IF NOT EXISTS idx_support_owner ON support_reports(account_id,received_at);
CREATE TABLE IF NOT EXISTS support_mail_tickets (
    ticket_hash TEXT PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
    payload_hash TEXT NOT NULL, expires_at INTEGER NOT NULL, consumed_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_support_ticket_expiry ON support_mail_tickets(expires_at);
"""
COMPONENTS = frozenset(("monitor","kad","general_court","cassation","supreme_court","calendar",
                        "telegram","database","update","login","licensing","mcp","submission",
                        "parser","download","startup","sync","unknown"))
CODES = frozenset(("timeout","network_unavailable","http_error","portal_changed","browser_unavailable",
                   "auth_required","access_denied","parse_error","invalid_document","file_io",
                   "disk_full","db_busy","db_error","update_failed","invalid_signature","lease_expired",
                   "session_replaced","unexpected_error","unknown"))
OS_FAMILIES = frozenset(("windows","android","ios","other"))
MAX_EVENTS = 20
MAX_BODY = 8192
RETENTION = 90 * 86400
TICKET_TTL = 24 * 3600


def validate_report(value):
    """Reject unknown fields rather than store arbitrary caller-controlled text."""
    if not isinstance(value, dict) or set(value) != {"client_report_id","app_version","build","os",
                                                       "os_build","events","consent"}:
        raise ValueError("Некорректный состав отчёта.")
    if value["consent"] is not True:
        raise ValueError("Необходимо согласие на отправку отчёта.")
    raw_id = value["client_report_id"]
    try:
        if not isinstance(raw_id, str) or str(uuid.UUID(raw_id)) != raw_id or uuid.UUID(raw_id).version != 4:
            raise ValueError()
    except (ValueError, AttributeError, TypeError):
        raise ValueError("Некорректный идентификатор отчёта.") from None
    if not isinstance(value["app_version"],str) or not re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,4}){1,3}",value["app_version"]):
        raise ValueError("Некорректная версия.")
    if type(value["build"]) is not int or not 0 <= value["build"] <= 9999999:
        raise ValueError("Некорректный номер сборки.")
    if not isinstance(value["os"],str) or value["os"] not in OS_FAMILIES:
        raise ValueError("Некорректная система.")
    if not isinstance(value["os_build"],str) or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){0,3}",value["os_build"]):
        raise ValueError("Некорректная версия системы.")
    events = value["events"]
    if not isinstance(events,list) or not 1 <= len(events) <= MAX_EVENTS:
        raise ValueError("Отчёт должен содержать от 1 до 20 событий.")
    for event in events:
        if not isinstance(event,dict) or set(event) != {"component","code","count"}:
            raise ValueError("Некорректное событие.")
        if (not isinstance(event["component"],str) or event["component"] not in COMPONENTS
                or not isinstance(event["code"],str) or event["code"] not in CODES
                or type(event["count"]) is not int or not 1 <= event["count"] <= 10000):
            raise ValueError("Некорректный код события.")
    payload = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",",":"))
    if len(payload) > MAX_BODY:
        raise ValueError("Отчёт слишком велик.")
    return payload


def _digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


class Reports:
    def __init__(self, service):
        self.service = service
        self.db.executescript(SCHEMA)

    @property
    def db(self):
        return self.service.db

    def _existing(self, owner, client_id):
        return self.db.execute("SELECT * FROM support_reports WHERE account_id=? AND client_report_id=?",
                               (owner,client_id)).fetchone()

    @staticmethod
    def view(row):
        return {"report_id":row["id"],"received_at":row["received_at"],"status":row["status"],
                "channel":row["channel"],"report":json.loads(row["payload"])}

    def _store_locked(self, owner, payload, channel):
        data = json.loads(payload)
        existing = self._existing(owner, data["client_report_id"])
        if existing:
            if existing["payload"] != payload:
                raise ValueError("Идентификатор отчёта уже использован для другого содержания.")
            return self.view(existing)
        report_id = str(uuid.uuid4())
        self.db.execute("INSERT INTO support_reports(id,account_id,client_report_id,payload,channel,received_at) "
                        "VALUES(?,?,?,?,?,?)",(report_id,owner,data["client_report_id"],payload,channel,self.service.now()))
        return self.view(self.db.execute("SELECT * FROM support_reports WHERE id=?",(report_id,)).fetchone())

    def submit(self, owner, data, *, authorize=None):
        payload = validate_report(data)
        if not self.service._reserve("support:report:" + str(owner), 10):
            raise RuntimeError("Слишком много отчётов. Повторите позже.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if authorize is not None and not authorize():
                raise PermissionError("Support session no longer authorized.")
            result = self._store_locked(owner,payload,"server")
            self.db.commit()
            return result
        except BaseException:
            self.db.rollback()
            raise

    def issue_ticket(self, owner, data, *, authorize=None):
        payload = validate_report(data)
        if not self.service._reserve("support:mail:" + str(owner), 5):
            raise RuntimeError("Слишком много запросов. Повторите позже.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if authorize is not None and not authorize():
                raise PermissionError("Support session no longer authorized.")
            ticket = secrets.token_urlsafe(32)
            expires = self.service.now() + TICKET_TTL
            self.db.execute("INSERT INTO support_mail_tickets(ticket_hash,account_id,payload_hash,expires_at) "
                            "VALUES(?,?,?,?)",(_digest(ticket),owner,_digest(payload),expires))
            self.db.commit()
            return {"ticket":ticket,"expires_at":expires,"report":json.loads(payload)}
        except BaseException:
            self.db.rollback()
            raise

    def import_mail(self, ticket, data, *, authorize=None, on_import=None):
        payload = validate_report(data)
        if not isinstance(ticket,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",ticket):
            raise ValueError("Некорректный или просроченный номер обращения.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if authorize is not None:
                authorize()
            now = self.service.now()
            row = self.db.execute("SELECT * FROM support_mail_tickets WHERE ticket_hash=?",(_digest(ticket),)).fetchone()
            if (not row or row["consumed_at"] is not None or row["expires_at"] <= now
                    or not hmac.compare_digest(row["payload_hash"],_digest(payload))):
                raise ValueError("Некорректный или просроченный номер обращения.")
            view = self._store_locked(row["account_id"],payload,"email")
            self.db.execute("UPDATE support_mail_tickets SET consumed_at=? WHERE ticket_hash=?",(now,_digest(ticket)))
            if on_import is not None:
                on_import(row["account_id"],view)
            self.db.commit()
            return view
        except BaseException:
            self.db.rollback()
            raise

    def list_for(self, account_id):
        return [self.view(row) for row in self.db.execute(
            "SELECT * FROM support_reports WHERE account_id=? ORDER BY received_at DESC,id DESC LIMIT 50",
            (account_id,)).fetchall()]

    def prune(self):
        now = self.service.now()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            reports = self.db.execute("DELETE FROM support_reports WHERE received_at<?",(now-RETENTION,)).rowcount
            tickets = self.db.execute("DELETE FROM support_mail_tickets WHERE expires_at<=? OR consumed_at IS NOT NULL",(now,)).rowcount
            self.db.commit()
            return {"reports":reports,"tickets":tickets}
        except BaseException:
            self.db.rollback()
            raise


def register_support_reports(app, service):
    reports = Reports(service)
    app.config["SUPPORT_REPORTS"] = reports

    def body():
        request.max_content_length = MAX_BODY
        return request.get_json(silent=True)

    def web_owner(raw):
        account = service.session(raw)
        return account["id"] if account else None

    def desktop_owner(raw, install_id):
        try:
            row = service._desktop(_token(raw),service.validate_install_id(install_id))
        except AuthError:
            return None
        if not row or row["revoked_at"] is not None or row["expires_at"] <= service.now() or row["released_at"] is not None:
            return None
        return row["account_id"]

    def reply(owner_lookup, operation, data):
        owner = owner_lookup()
        if owner is None:
            return jsonify({"error":"Требуется вход."}),401
        # The same token/device must still belong to this owner under the
        # database write lock, not merely when the HTTP request was admitted.
        try:
            return jsonify(operation(owner,data,authorize=lambda:owner_lookup()==owner)),200
        except PermissionError:
            return jsonify({"error":"Требуется вход."}),401
        except ValueError as ex:
            return jsonify({"error":str(ex)}),400
        except RuntimeError as ex:
            return jsonify({"error":str(ex)}),429

    @app.get("/api/account/support/reports")
    def list_reports():
        owner = web_owner(authenticated_token())
        if owner is None:
            return jsonify({"error":"Требуется вход."}),401
        return jsonify({"reports":reports.list_for(owner)})

    @app.post("/api/account/support/reports")
    def submit_report():
        raw = authenticated_token()
        return reply(lambda:web_owner(raw),reports.submit,body())

    @app.post("/api/account/support/mail-ticket")
    def issue_mail_ticket():
        raw = authenticated_token()
        return reply(lambda:web_owner(raw),reports.issue_ticket,body())

    @app.post("/api/account/desktop/support/reports")
    def desktop_report():
        data = body()
        if not isinstance(data,dict) or set(data) != {"install_id","report"}:
            return jsonify({"error":"Некорректный запрос."}),400
        raw = bearer_token()
        return reply(lambda:desktop_owner(raw,data["install_id"]),reports.submit,data["report"])

    @app.post("/api/account/desktop/support/mail-ticket")
    def desktop_mail_ticket():
        data = body()
        if not isinstance(data,dict) or set(data) != {"install_id","report"}:
            return jsonify({"error":"Некорректный запрос."}),400
        raw = bearer_token()
        return reply(lambda:desktop_owner(raw,data["install_id"]),reports.issue_ticket,data["report"])
