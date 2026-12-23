"""Separate staff authentication, least-privilege dashboard and audited owner actions."""
import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone

from flask import jsonify, request
from werkzeug.security import generate_password_hash, check_password_hash

from .accounts import AuthError, normalize_email, _password
from .web_auth import trusted_origin
from .storage import _iso
from .staff_mfa import cipher_from_env,new_seed,matching_step

SCHEMA = """
CREATE TABLE IF NOT EXISTS staff_users (
    id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('owner','support')),
    enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
    totp_secret TEXT, last_totp_step INTEGER NOT NULL DEFAULT -1
);
CREATE TABLE IF NOT EXISTS staff_sessions (
    token_hash TEXT PRIMARY KEY, staff_id INTEGER NOT NULL REFERENCES staff_users(id),
    expires_at INTEGER NOT NULL, revoked_at INTEGER
);
CREATE TABLE IF NOT EXISTS staff_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, staff_id INTEGER NOT NULL REFERENCES staff_users(id),
    action TEXT NOT NULL, target TEXT NOT NULL, reason TEXT NOT NULL,
    before_value TEXT, after_value TEXT, created_at INTEGER NOT NULL
);
"""
COOKIE = "__Host-CourtMonitorStaff"
TTL = 8*3600
REASONS = frozenset(("courtesy_extension","manual_payment_verified","pilot_extension","technical_issue",
                     "security_review","nonpayment","owner_decision"))
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
DIGEST = re.compile(r"[a-f0-9]{64}")


def digest(value):
    return hashlib.sha256(value.encode("ascii")).hexdigest()


def csrf_for(raw):
    return digest("court-staff-csrf-v1:" + raw)


def cookie_token():
    raw = request.cookies.get(COOKIE,"")
    return raw if TOKEN.fullmatch(raw) else ""


def authenticated():
    raw = cookie_token()
    if not raw:
        return ""
    if request.method not in ("GET","HEAD","OPTIONS"):
        supplied = request.headers.get("X-Court-Staff-CSRF","")
        if not DIGEST.fullmatch(supplied) or not hmac.compare_digest(supplied,csrf_for(raw)):
            return ""
    return raw


class Staff:
    def __init__(self,accounts,reports):
        self.accounts=accounts
        self.reports=reports
        self.db.executescript(SCHEMA)
        self.mfa=cipher_from_env(os.environ.get("STAFF_MFA_FERNET_KEY"))
        self.db.execute("BEGIN IMMEDIATE")
        try:
            cols={r[1] for r in self.db.execute("PRAGMA table_info(staff_users)")}
            if "totp_secret" not in cols:
                self.db.execute("ALTER TABLE staff_users ADD COLUMN totp_secret TEXT")
            if "last_totp_step" not in cols:
                self.db.execute("ALTER TABLE staff_users ADD COLUMN last_totp_step INTEGER NOT NULL DEFAULT -1")
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    @property
    def db(self):
        return self.accounts.db

    def now(self):
        return self.accounts.now()

    def create_staff(self,email,password,role):
        """Only server operator CLI invokes provisioning; no user-facing registration."""
        email=normalize_email(email)
        password=_password(password)
        if role not in ("owner","support"):
            raise ValueError("Недопустимая роль.")
        hashed=generate_password_hash(password,method="scrypt")
        seed,encrypted=new_seed(self.mfa)
        self.db.execute("INSERT INTO staff_users(email,password_hash,role,totp_secret) VALUES(?,?,?,?)",(email,hashed,role,encrypted))
        self.db.commit()
        return seed

    def reset_staff_password(self,email,password):
        email=normalize_email(email)
        hashed=generate_password_hash(_password(password),method="scrypt")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row=self.db.execute("SELECT id FROM staff_users WHERE email=?",(email,)).fetchone()
            if not row:
                raise ValueError("Сотрудник не найден.")
            self.db.execute("UPDATE staff_users SET password_hash=? WHERE id=?",(hashed,row["id"]))
            self.db.execute("UPDATE staff_sessions SET revoked_at=COALESCE(revoked_at,?) WHERE staff_id=?",
                            (self.now(),row["id"]))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def reset_staff_mfa(self,email):
        email=normalize_email(email)
        seed,encrypted=new_seed(self.mfa)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row=self.db.execute("SELECT id FROM staff_users WHERE email=?",(email,)).fetchone()
            if not row:
                raise ValueError("Сотрудник не найден.")
            self.db.execute("UPDATE staff_users SET totp_secret=?,last_totp_step=-1 WHERE id=?",(encrypted,row["id"]))
            self.db.execute("UPDATE staff_sessions SET revoked_at=COALESCE(revoked_at,?) WHERE staff_id=?",
                            (self.now(),row["id"]))
            self.db.commit()
            return seed
        except BaseException:
            self.db.rollback()
            raise

    def disable_staff(self,email):
        email=normalize_email(email)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row=self.db.execute("SELECT id FROM staff_users WHERE email=?",(email,)).fetchone()
            if not row:
                raise ValueError("Сотрудник не найден.")
            self.db.execute("UPDATE staff_users SET enabled=0 WHERE id=?",(row["id"],))
            self.db.execute("UPDATE staff_sessions SET revoked_at=COALESCE(revoked_at,?) WHERE staff_id=?",
                            (self.now(),row["id"]))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def login(self,email,password,otp,ip):
        if not self.accounts._reserve("staff:ip:"+ip,30):
            return None,True
        try:
            email=normalize_email(email)
        except AuthError:
            return None,False
        if not self.accounts._reserve("staff:email:"+email,5):
            return None,True
        row=self.db.execute("SELECT * FROM staff_users WHERE email=?",(email,)).fetchone()
        hashed=row["password_hash"] if row else self.accounts.dummy_hash
        try:
            valid=check_password_hash(hashed,_password(password))
        except (AuthError,ValueError):
            valid=False
        if not row or not valid or not row["enabled"]:
            return None,False
        if matching_step(self.mfa,row["totp_secret"],otp,self.now()) is None:
            return None,False
        raw=secrets.token_urlsafe(32)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            fresh=self.db.execute("SELECT * FROM staff_users WHERE id=?",(row["id"],)).fetchone()
            if (not fresh or not fresh["enabled"] or fresh["password_hash"]!=hashed
                    or fresh["totp_secret"]!=row["totp_secret"]):
                self.db.commit()
                return None,False
            step=matching_step(self.mfa,fresh["totp_secret"],otp,self.now())
            if step is None or step<=fresh["last_totp_step"]:
                self.db.commit()
                return None,False
            # Single-use code across all WSGI workers, atomically with session issuance.
            self.db.execute("UPDATE staff_users SET last_totp_step=? WHERE id=?",(step,row["id"]))
            self.db.execute("DELETE FROM staff_sessions WHERE expires_at<=?",(self.now(),))
            self.db.execute("INSERT INTO staff_sessions(token_hash,staff_id,expires_at) VALUES(?,?,?)",
                            (digest(raw),row["id"],self.now()+TTL))
            self.db.commit()
            return raw,False
        except BaseException:
            self.db.rollback()
            raise

    def session(self,raw):
        if not isinstance(raw,str) or not TOKEN.fullmatch(raw):
            return None
        return self.db.execute(
            "SELECT u.id,u.email,u.role FROM staff_sessions s JOIN staff_users u ON u.id=s.staff_id "
            "WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>? AND u.enabled=1",
            (digest(raw),self.now())).fetchone()

    def logout(self,raw):
        if TOKEN.fullmatch(raw):
            self.db.execute("UPDATE staff_sessions SET revoked_at=COALESCE(revoked_at,?) WHERE token_hash=?",
                            (self.now(),digest(raw)))
            self.db.commit()

    def audit(self,staff_id,action,target,reason,before,after):
        self.db.execute("INSERT INTO staff_audit(staff_id,action,target,reason,before_value,after_value,created_at) "
                        "VALUES(?,?,?,?,?,?,?)",(staff_id,action,str(target),reason,before,after,self.now()))

    def accounts_page(self, after, email=None):
        # Only allowlisted fields: no password hashes, pay tokens, activation keys,
        # provider IDs, installation fingerprints, case data or local paths.
        rows=self.db.execute(
            "SELECT a.id,a.email,a.trial_until,f.paid_until,f.status,f.auto_renew,"
            "(SELECT COUNT(*) FROM support_reports r WHERE r.account_id=a.id AND r.status!='resolved') AS open_reports,"
            "(SELECT COUNT(*) FROM account_sessions s JOIN desktop_permits p ON p.token_hash=s.token_hash "
            "WHERE s.account_id=a.id AND s.kind='desktop' AND s.revoked_at IS NULL AND s.expires_at>? "
            "AND p.released_at IS NULL) AS desktop_sessions "
            "FROM personal_accounts a JOIN firms f ON f.id=a.firm_id WHERE a.id>? AND (? IS NULL OR a.email=?) ORDER BY a.id LIMIT 50",
            (self.now(),after,email,email)).fetchall()
        return [dict(row) for row in rows]

    def account_detail(self,account_id):
        row=self.db.execute("SELECT a.id,a.email,a.trial_until,f.paid_until,f.status,f.auto_renew,f.id AS firm_id "
                            "FROM personal_accounts a JOIN firms f ON f.id=a.firm_id WHERE a.id=?",(account_id,)).fetchone()
        if not row:
            return None
        view={k:row[k] for k in ("id","email","trial_until","paid_until","status","auto_renew")}
        view["payment_review"]=self.accounts.st.payment_review_pending(row["firm_id"])
        view["reports"]=self.reports.list_for(account_id)
        view["desktop_permits"]=[dict(r) for r in self.db.execute(
            "SELECT p.lease_until,p.released_at,s.revoked_at,s.expires_at FROM account_sessions s "
            "JOIN desktop_permits p ON p.token_hash=s.token_hash WHERE s.account_id=? "
            "ORDER BY s.expires_at DESC LIMIT 10",(account_id,)).fetchall()]
        view["orders"]=[dict(r) for r in self.db.execute(
            "SELECT amount,currency,period_days,mode,provider_status,credited_until,refunded_amount,created_at "
            "FROM payment_orders WHERE firm_id=? ORDER BY created_at DESC LIMIT 50",(row["firm_id"],)).fetchall()]
        return view

    def import_mail_report(self,raw,data):
        """One-time attachment from the user's cabinet; never trust email From."""
        user=self.session(raw)
        if not user:
            raise PermissionError()
        if not self.accounts._reserve("staff:report-import:"+str(user["id"]),20):
            raise RuntimeError("Слишком много попыток. Повторите позже.")
        if set(data)!={"ticket","report"}:
            raise ValueError("Нужен JSON-отчёт с номером обращения.")
        result={}
        def authorize():
            fresh=self.session(raw)
            if not fresh or fresh["id"]!=user["id"]:
                raise PermissionError()
        def record(account_id,view):
            result["account_id"]=account_id
            self.audit(user["id"],"report_email_import",view["report_id"],"support_work",None,"imported")
        view=self.reports.import_mail(data["ticket"],data["report"],authorize=authorize,on_import=record)
        return {"account_id":result["account_id"],"report_id":view["report_id"]}

    def change_report(self,staff,report_id,status):
        if status not in ("reviewing","resolved"):
            raise ValueError("Недопустимый статус.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            current=self.db.execute("SELECT enabled FROM staff_users WHERE id=?",(staff["id"],)).fetchone()
            if not current or not current["enabled"]:
                raise PermissionError()
            row=self.db.execute("SELECT status FROM support_reports WHERE id=?",(report_id,)).fetchone()
            if not row:
                raise ValueError("Отчёт не найден.")
            if row["status"]!=status:
                self.db.execute("UPDATE support_reports SET status=? WHERE id=?",(status,report_id))
                self.audit(staff["id"],"report_status",report_id,"support_work",row["status"],status)
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def owner_action(self,staff,account_id,data):
        if staff["role"]!="owner":
            raise PermissionError()
        if not isinstance(data,dict) or not isinstance(data.get("reason"),str) or data["reason"] not in REASONS:
            raise ValueError("Укажите основание.")
        action=data.get("action")
        if action=="extend":
            if set(data)!={"action","reason","days","expected_paid_until"} or type(data["days"]) is not int or not 1<=data["days"]<=365:
                raise ValueError("Некорректный срок.")
        elif action in ("block","unblock"):
            if set(data)!={"action","reason","expected_status"}:
                raise ValueError("Некорректный запрос.")
        else:
            raise ValueError("Неизвестное действие.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            current=self.db.execute("SELECT enabled,role FROM staff_users WHERE id=?",(staff["id"],)).fetchone()
            if not current or not current["enabled"] or current["role"]!="owner":
                raise PermissionError()
            row=self.db.execute("SELECT f.id,f.status,f.paid_until FROM personal_accounts a JOIN firms f ON f.id=a.firm_id WHERE a.id=?",
                                (account_id,)).fetchone()
            if not row:
                raise ValueError("Аккаунт не найден.")
            # Staff cannot silently resolve a refund hold or enable automatic payment.
            if action in ("extend","unblock") and self.accounts.st.payment_review_pending(row["id"]):
                raise ValueError("Сначала завершите отдельную сверку возврата.")
            if action=="extend":
                before=row["paid_until"]
                if before!=data["expected_paid_until"]:
                    raise ValueError("Срок изменился. Обновите кабинет.")
                now=datetime.fromtimestamp(self.now(),timezone.utc).replace(tzinfo=None)
                current=self.accounts.st._parse(before)
                after=_iso(max(current or now,now)+timedelta(days=data["days"]))
                # Extending never unblocks a security hold or writes a fictitious payment.
                self.db.execute("UPDATE firms SET paid_until=? WHERE id=?",(after,row["id"]))
            else:
                before=row["status"]
                if before!=data["expected_status"]:
                    raise ValueError("Статус изменился. Обновите кабинет.")
                after="blocked" if action=="block" else "active"
                self.db.execute("UPDATE firms SET status=? WHERE id=?",(after,row["id"]))
                if action=="block":
                    self.accounts.st._revoke_personal_consent_locked(row["id"],datetime.fromtimestamp(self.now(),timezone.utc).replace(tzinfo=None))
                    self.db.execute("UPDATE firms SET auto_renew=0 WHERE id=?",(row["id"],))
            self.audit(staff["id"],action,account_id,data["reason"],before,after)
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise


def register_staff(app,accounts,reports):
    staff=Staff(accounts,reports)
    app.config["STAFF"]=staff
    # Disabled by default; deployment must explicitly enable the private management surface.
    app.config["STAFF_DASHBOARD_ENABLED"]=os.environ.get("STAFF_DASHBOARD_ENABLED")=="1"

    @app.before_request
    def staff_surface_gate():
        if (request.path=="/staff" or request.path.startswith("/api/staff/")) and (not app.config["STAFF_DASHBOARD_ENABLED"] or staff.mfa is None):
            return jsonify({"error":"Панель не включена."}),404,{"Cache-Control":"no-store"}


    def fail(message,code):
        return jsonify({"error":message}),code

    def body():
        request.max_content_length=8192
        value=request.get_json(silent=True)
        return value if isinstance(value,dict) else {}

    def auth():
        return staff.session(authenticated())

    @app.after_request
    def private_staff(response):
        if request.path.startswith("/api/staff/") or request.path=="/staff":
            response.headers["Cache-Control"]="no-store"
        return response

    @app.post("/api/staff/login")
    def staff_login():
        if not trusted_origin(app.config["PUBLIC_BASE_URL"]) or not request.is_json:
            return fail("Недопустимый источник.",403)
        data=body()
        raw,throttle=staff.login(data.get("email"),data.get("password"),data.get("otp"),request.remote_addr or "unknown")
        if throttle:
            return fail("Слишком много попыток. Повторите позже.",429)
        if not raw:
            return fail("Неверные данные входа или код.",401)
        old=cookie_token()
        if old:
            staff.logout(old)
        response=jsonify({"ok":True})
        response.set_cookie(COOKIE,raw,max_age=TTL,secure=True,httponly=True,samesite="Lax",path="/")
        return response

    @app.post("/api/staff/logout")
    def staff_logout():
        if not auth():
            return fail("Требуется вход.",401)
        staff.logout(cookie_token())
        response=jsonify({"ok":True})
        response.delete_cookie(COOKIE,secure=True,httponly=True,samesite="Lax",path="/")
        return response

    @app.get("/api/staff/me")
    def staff_me():
        user=auth()
        return jsonify({"email":user["email"],"role":user["role"]}) if user else fail("Требуется вход.",401)

    @app.get("/api/staff/accounts")
    def staff_accounts():
        if not auth():
            return fail("Требуется вход.",401)
        try:
            after=int(request.args.get("after","0"))
            if not 0<=after<=2**63-1:
                raise ValueError()
        except ValueError:
            return fail("Некорректная страница.",400)
        try:
            email=normalize_email(request.args["email"]) if "email" in request.args else None
        except AuthError:
            return fail("Некорректный адрес.",400)
        return jsonify({"accounts":staff.accounts_page(after,email)})

    @app.get("/api/staff/accounts/<int:account_id>")
    def staff_account(account_id):
        if not auth():
            return fail("Требуется вход.",401)
        detail=staff.account_detail(account_id)
        return jsonify(detail) if detail else fail("Аккаунт не найден.",404)

    @app.post("/api/staff/reports/import-email")
    def staff_import_email():
        raw=authenticated()
        if not staff.session(raw):
            return fail("Требуется вход.",401)
        if not trusted_origin(app.config["PUBLIC_BASE_URL"]) or not request.is_json:
            return fail("Недопустимый источник.",403)
        try:
            result=staff.import_mail_report(raw,body())
        except PermissionError:
            return fail("Недостаточно прав.",403)
        except RuntimeError as ex:
            return fail(str(ex),429)
        except ValueError as ex:
            return fail(str(ex),400)
        return jsonify(result)

    @app.post("/api/staff/reports/<report_id>/status")
    def staff_report(report_id):
        user=auth()
        if not user:
            return fail("Требуется вход.",401)
        data=body()
        if set(data)!={"status"} or not isinstance(data["status"],str):
            return fail("Некорректный запрос.",400)
        try:
            staff.change_report(user,report_id,data["status"])
        except PermissionError:
            return fail("Недостаточно прав.",403)
        except ValueError as ex:
            return fail(str(ex),400)
        return jsonify({"ok":True})

    @app.post("/api/staff/accounts/<int:account_id>/license")
    def staff_license(account_id):
        user=auth()
        if not user:
            return fail("Требуется вход.",401)
        if user["role"]!="owner":
            return fail("Недостаточно прав.",403)
        try:
            staff.owner_action(user,account_id,body())
        except PermissionError:
            return fail("Недостаточно прав.",403)
        except ValueError as ex:
            return fail(str(ex),409)
        return jsonify({"ok":True})

    @app.get("/api/staff/audit")
    def staff_audit():
        user=auth()
        if not user:
            return fail("Требуется вход.",401)
        if user["role"]!="owner":
            return fail("Недостаточно прав.",403)
        rows=staff.db.execute("SELECT a.id,u.email,a.action,a.target,a.reason,a.before_value,a.after_value,a.created_at "
                              "FROM staff_audit a JOIN staff_users u ON u.id=a.staff_id ORDER BY a.id DESC LIMIT 100").fetchall()
        return jsonify({"audit":[dict(row) for row in rows]})
