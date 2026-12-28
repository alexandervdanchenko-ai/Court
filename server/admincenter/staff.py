"""Separate staff authentication, least-privilege dashboard and audited owner actions."""
import hashlib
import hmac
import json
import os
import re
import secrets
from contextlib import contextmanager
from functools import wraps
from datetime import datetime, timedelta, timezone

from flask import jsonify, request
from werkzeug.security import generate_password_hash, check_password_hash

from .accounts import AuthError, normalize_email, _password
from .web_auth import trusted_origin
from .storage import _iso
from .staff_mfa import cipher_from_env,new_seed,matching_step
from .versioned_tariff import synthetic_versioned_enabled, LEGACY_MINOR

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
-- One successful owner license mutation per explicitly supplied operation identifier.
-- No raw session token, credential, payment, or case data is stored in this ledger.
CREATE TABLE IF NOT EXISTS staff_license_operations (
    operation_id TEXT PRIMARY KEY NOT NULL,
    staff_id INTEGER NOT NULL REFERENCES staff_users(id),
    account_id INTEGER NOT NULL,
    request_hash TEXT NOT NULL CHECK(length(request_hash)=64),
    audit_id INTEGER NOT NULL UNIQUE REFERENCES staff_audit(id)
);
-- Read-mostly owner payment dashboard. No new payment records or side effects.
CREATE INDEX IF NOT EXISTS idx_staff_payments_created
    ON payment_orders(created_at DESC) WHERE provider='yookassa';
CREATE INDEX IF NOT EXISTS idx_staff_payments_received
    ON payments(received_at DESC) WHERE provider='yookassa';
CREATE INDEX IF NOT EXISTS idx_staff_refund_updated
    ON payment_review_holds(updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_staff_refund_observed
    ON payment_orders(COALESCE(observed_at,created_at) DESC)
    WHERE provider='yookassa' AND CAST(refunded_amount AS NUMERIC)>0;
"""
COOKIE = "__Host-CourtMonitorStaff"
TTL = 8*3600
REASONS = frozenset(("courtesy_extension","manual_payment_verified","pilot_extension","technical_issue",
                     "security_review","nonpayment","owner_decision"))
TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")
DIGEST = re.compile(r"[a-f0-9]{64}")
OPERATION_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}")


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
        cur=self.db.execute("INSERT INTO staff_audit(staff_id,action,target,reason,before_value,after_value,created_at) "
                            "VALUES(?,?,?,?,?,?,?)",(staff_id,action,str(target),reason,before,after,self.now()))
        return cur.lastrowid

    def accounts_page(self, after, email=None):
        with self._read_snapshot():
            return self._accounts_page(after,email)

    def _accounts_page(self, after, email=None):
        now=self.now()
        # Only allowlisted fields: no password hashes, pay tokens, activation keys,
        # provider IDs, installation fingerprints, case data or local paths.
        rows=self.db.execute(
            "SELECT a.id,a.email,a.trial_until,f.paid_until,f.status,f.auto_renew,f.id AS _firm_id,"
            "(SELECT COUNT(*) FROM support_reports r WHERE r.account_id=a.id AND r.status!='resolved') AS open_reports,"
            "(SELECT COUNT(*) FROM account_sessions s JOIN desktop_permits p ON p.token_hash=s.token_hash "
            "WHERE s.account_id=a.id AND s.kind='desktop' AND s.revoked_at IS NULL AND s.expires_at>? "
            "AND p.released_at IS NULL) AS desktop_sessions "
            "FROM personal_accounts a JOIN firms f ON f.id=a.firm_id WHERE a.id>? AND (? IS NULL OR a.email=?) ORDER BY a.id LIMIT 50",
            (now,after,email,email)).fetchall()
        result=[]
        for row in rows:
            item=dict(row)
            firm=item.pop('_firm_id')
            access=self._entitlement(firm,now)
            item['access_state']=self._access_state(item['status'],self.accounts.st.payment_review_pending(firm),access)
            result.append(item)
        return result

    @contextmanager
    def _read_snapshot(self):
        # Use the same read snapshot for the canonical entitlement and staff
        # projections; never commit or roll back a caller-owned transaction.
        db=self.db
        owned=not db.in_transaction
        if owned: db.execute("BEGIN")
        try:
            yield
        finally:
            if owned: db.rollback()

    def _entitlement(self,firm_id,now):
        moment=datetime.fromtimestamp(now,timezone.utc).replace(tzinfo=None)
        try:
            return self.accounts.st.personal_entitlement(firm_id,moment)
        except (TypeError,ValueError,OverflowError,OSError):
            # Unreadable records must not project paid access or a trial.
            return {"subscription_kind":"unavailable","trial_status":"unavailable",
                    "effective_until":None,"active":False}

    @staticmethod
    def _access_state(status, review, access):
        if status != 'active':
            return 'blocked'
        if review:
            return 'review'
        kind=access.get('subscription_kind')
        if access.get('active') is True:
            return {'trial':'trial','paid':'active_subscription','complimentary':'owner_complimentary'}.get(kind,'unavailable')
        return 'expired' if kind=='inactive' else 'unavailable'


    def _tochka_credited_sql(self):
        """Read only accepted production settlement evidence; missing stage is empty.

        Neither the fixture table nor a payment row alone proves a credit.
        The exact reviewed immutable schema and all cross-bindings are required.
        No provider identifiers are projected out of this internal CTE.
        """
        empty = "SELECT NULL AS order_id,NULL AS ledger_id,NULL AS amount_minor,NULL AS received_at WHERE 0"
        try:
            from . import tochka_purchase_reservation as R
            from . import tochka_production_checkout as C
            R._assert_schema(self.db, R.TARIFF_SCHEMA)
            R._assert_schema(self.db, R._SCHEMA)
            R._assert_schema(self.db, C._SCHEMA)
        except (ImportError, ValueError):
            return empty
        return """
            SELECT e.order_id,e.ledger_id,a.amount_minor,p.received_at
            FROM tochka_financial_settlement_evidence e
            JOIN tochka_purchase_attempts t ON t.order_id=e.order_id
              AND t.request_digest=e.request_digest AND t.operation_id=e.operation_id
              AND t.phase='operation_bound'
            JOIN tochka_purchase_authorizations a ON a.order_id=e.order_id
              AND a.firm_id=e.firm_id AND a.request_digest=e.request_digest
            JOIN personal_accounts pa ON pa.id=a.account_id AND pa.firm_id=e.firm_id
            JOIN valid_versioned_order_tariffs v ON v.order_id=e.order_id
              AND v.version=a.version AND v.amount_minor=a.amount_minor
              AND v.policy_id=a.policy_id AND v.consent_digest=a.consent_digest
            JOIN payment_orders o ON o.order_id=e.order_id AND o.firm_id=e.firm_id
              AND o.provider='tochka' AND o.mode='manual' AND o.shop_id=a.merchant_id
              AND o.provider_status='succeeded' AND o.currency='RUB' AND o.period_days=30
              AND o.provider_payment_id=e.payment_id AND o.credited_until=e.credited_until
              AND o.refunded_amount='0.00'
              AND o.amount=printf('%d.%02d',a.amount_minor/100,a.amount_minor%100)
            JOIN payments p ON p.id=e.ledger_id AND p.firm_id=e.firm_id
              AND p.provider='tochka' AND p.ext_id=e.payment_id
              AND p.amount=o.amount AND p.period_days=30 AND p.new_paid_until=e.credited_until
            WHERE strftime('%Y-%m-%d %H:%M:%S',e.settled_at,'unixepoch')=p.received_at
              AND e.settled_at<=:now
              AND NOT EXISTS(SELECT 1 FROM payment_review_holds h WHERE h.order_id=e.order_id)
        """

    def account_detail(self,account_id):
        with self._read_snapshot():
            return self._account_detail(account_id)

    def _account_detail(self,account_id):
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
        # Aggregate all outstanding signed permits, not just the ten history rows.
        # This is permission state (not online presence). No device identifiers
        # or LAN connection metadata are collected or returned.
        now=self.now()
        leases=self.db.execute(
            "SELECT MAX(p.lease_until) AS outstanding, "
            "MAX(CASE WHEN s.revoked_at IS NULL AND s.expires_at>? "
            "THEN p.lease_until END) AS current FROM account_sessions s "
            "JOIN desktop_permits p ON p.token_hash=s.token_hash "
            "WHERE s.account_id=? AND s.kind='desktop' AND p.released_at IS NULL "
            "AND p.lease_until>?",(now,account_id,now)).fetchone()
        entitlement=self._entitlement(row["firm_id"],now)
        # Keep raw paid_until for the legacy owner's optimistic operation
        # check; the effective access and trial state are separate fields.
        view["entitlement"]={
            "subscription_kind":entitlement["subscription_kind"],
            "trial_status":entitlement["trial_status"],
            "effective_until":_iso(entitlement["effective_until"]) if entitlement["effective_until"] else None,
            "active":entitlement["active"],
        }
        view["access_state"]=self._access_state(row["status"],view["payment_review"],entitlement)
        if row["status"]!="active":
            lease_state="blocked"
        elif view["payment_review"]:
            lease_state="review"
        elif not entitlement["active"]:
            lease_state="inactive"
        elif leases["current"] is not None:
            lease_state="issued"
        elif leases["outstanding"] is not None:
            lease_state="previous_session"
        else:
            lease_state="awaiting_desktop"
        view["device_access"]={
            "checked_at":now,
            "desktop":{"state":lease_state,
                       "lease_until":leases["current"] or leases["outstanding"]},
            # Future LAN grants are local to trusted peers. The staff dashboard
            # is not an authoritative registry of them and has no revoke route.
            "mobile":{"visibility":"local_only","remote_revoke":False},
        }
        view["orders"]=[dict(r) for r in self.db.execute(
            f"""WITH tochka_credited AS ({self._tochka_credited_sql()}) SELECT CASE WHEN o.provider IN ('tochka','yookassa') THEN o.provider ELSE 'other' END AS provider,
                      o.amount,o.currency,o.period_days,o.mode,
                      CASE WHEN o.provider='tochka' AND tc.order_id IS NULL THEN NULL ELSE o.provider_status END AS provider_status,
                      CASE WHEN o.provider='tochka' AND tc.order_id IS NULL THEN NULL ELSE o.credited_until END AS credited_until,
                      o.refunded_amount,o.created_at,
                      CASE WHEN CAST(o.refunded_amount AS NUMERIC)>0 THEN 'refunded'
                           WHEN tc.order_id IS NOT NULL THEN 'credited'
                           WHEN o.provider='yookassa' AND o.provider_status='succeeded' AND o.credited_until IS NOT NULL
                             AND p.new_paid_until=o.credited_until AND p.amount=o.amount
                             AND p.period_days=o.period_days THEN 'credited'
                           WHEN o.credited_until IS NOT NULL OR p.ext_id IS NOT NULL
                             OR o.provider_status NOT IN ('pending','canceled') THEN 'reconciliation'
                           WHEN o.provider_status='canceled' THEN 'canceled'
                           ELSE 'pending' END AS payment_state,
                      CASE WHEN o.provider='tochka' THEN 'not_observed' ELSE 'unverified' END AS receipt_state
               FROM payment_orders o LEFT JOIN payments p ON p.provider=o.provider
                   AND p.ext_id=o.provider_payment_id AND p.firm_id=o.firm_id
               LEFT JOIN tochka_credited tc ON tc.order_id=o.order_id
               WHERE o.firm_id=:firm ORDER BY o.created_at DESC LIMIT 50""",{"firm":row["firm_id"],"now":now}).fetchall()]
        return view


    def dashboard_summary(self, user, month=None):
        with self._read_snapshot():
            return self._dashboard_summary(user,month)

    def _dashboard_summary(self, user, month=None):
        """Owner-only point-in-time counters, not a financial statement.

        Month is the UTC verified ledger receipt month. The monetary counter
        includes exact historical personal 2000 RUB/30-day legacy orders,
        reviewed immutable Tochka production settlement, and only in the
        explicitly enabled synthetic versioned fixture, legacy price snapshots.
        Matching ledger rows and no
        recorded refund (including partial) remain mandatory.
        Historic payment method is not persisted; fees/tax/net receipts are
        not represented. The access counts follow canonical personal entitlement,
        not the raw firm deadline or the financial counter.
        All counters use a single read snapshot and expose no identifiers.
        """
        if not user or user["role"] != "owner":
            raise PermissionError()
        now = self.now()
        moment = datetime.fromtimestamp(now, timezone.utc)
        if month is None:
            month = moment.strftime("%Y-%m")
        if not isinstance(month, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}", month):
            raise ValueError("Invalid UTC month")
        try:
            start = datetime.strptime(month + "-01", "%Y-%m-%d")
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        except (ValueError, OverflowError):
            raise ValueError("Invalid UTC month") from None
        counts=dict(total_accounts=0,active_subscription=0,owner_complimentary=0,trial=0,expired=0,blocked=0,review=0,unavailable=0)
        rows=self.db.execute("""SELECT f.id,f.status,
            EXISTS(SELECT 1 FROM payment_review_holds h WHERE h.firm_id=f.id
                   AND h.resolved_at IS NULL) AS review
            FROM personal_accounts a JOIN firms f ON f.id=a.firm_id""").fetchall()
        for account in rows:
            counts["total_accounts"]+=1
            access=self._entitlement(account["id"],now)
            state=self._access_state(account["status"],account["review"],access)
            counts[state]+=1
        row = self.db.execute(f"""
            WITH tochka_credited AS ({self._tochka_credited_sql()}), confirmed AS (
                SELECT COUNT(*) AS n, COALESCE(SUM(
                    CASE WHEN ss.order_id IS NULL THEN :legacy_minor ELSE v.amount_minor END),0) AS minor
                FROM payments p
                JOIN payment_orders o ON o.provider=p.provider
                    AND o.provider_payment_id=p.ext_id AND o.firm_id=p.firm_id
                JOIN personal_accounts a ON a.firm_id=p.firm_id
                LEFT JOIN payment_order_tariff_snapshots ss ON ss.order_id=o.order_id
                LEFT JOIN valid_versioned_order_tariffs v ON v.order_id=o.order_id
                WHERE p.provider='yookassa' AND o.mode IN ('manual','renew')
                  AND o.provider_status='succeeded' AND o.currency='RUB'
                  AND ((ss.order_id IS NULL AND o.amount='2000.00')
                       OR (:versioned_enabled=1 AND v.order_id IS NOT NULL))
                  AND p.amount=o.amount
                  AND o.period_days=30 AND p.period_days=o.period_days
                  AND o.refunded_amount='0.00'
                  AND o.credited_until IS NOT NULL AND p.new_paid_until=o.credited_until
                  AND strftime('%Y-%m-%d %H:%M:%S',p.received_at)=p.received_at
                  AND p.received_at>=:start AND p.received_at<:end
                  AND p.received_at<=:checked
                  AND NOT EXISTS(SELECT 1 FROM payment_review_holds h
                                 WHERE h.order_id=o.order_id)
            )
            SELECT (SELECT COUNT(*) FROM support_reports r
                    JOIN personal_accounts a ON a.id=r.account_id
                    WHERE r.status IN ('new','reviewing')) AS open_reports,
                   (SELECT n FROM confirmed)+(SELECT COUNT(*) FROM tochka_credited WHERE received_at>=:start AND received_at<:end) AS confirmed_unrefunded_payments,
                   (SELECT minor FROM confirmed)+(SELECT COALESCE(SUM(amount_minor),0) FROM tochka_credited WHERE received_at>=:start AND received_at<:end) AS confirmed_unrefunded_minor
        """, {"now": now, "start": _iso(start), "end": _iso(end),
               "checked": _iso(moment), "legacy_minor": LEGACY_MINOR,
               "versioned_enabled": int(synthetic_versioned_enabled())}).fetchone()
        result = {**counts,**dict(row)}
        minor = result.pop("confirmed_unrefunded_minor")
        if synthetic_versioned_enabled():
            result["confirmed_unrefunded_minor"] = minor
        # Integer arithmetic throughout. Keep historical whole-ruble API
        # type, and expose exact decimal text for sums with kopecks.
        result["confirmed_unrefunded_rub"] = minor//100 if minor%100==0 else f"{minor//100}.{minor%100:02d}"
        result.update(month=month, checked_at=now)
        return result

    def payment_events(self,user,before_at,before_seq,limit):
        with self._read_snapshot():
            return self._payment_events(user,before_at,before_seq,limit)

    def _payment_events(self,user,before_at,before_seq,limit):
        """Owner-only recent personal payment orders, with stable event-time keyset pagination.

        The verified payment ledger is the credit clock. A later provider reconciliation
        does not turn an old credited payment into a new one. Refund holds have their own
        update timestamp; uncredited refunds use the latest stored verified observation.
        Each stream is bounded before merging. No provider API calls or account mutations.
        """
        if user["role"]!="owner":
            raise PermissionError()
        now=self.now()
        params={"before_at":before_at,"before_seq":before_seq,"take":limit+1,"now":now}
        rows=self.db.execute(f"""
            WITH tochka_credited AS ({self._tochka_credited_sql()}), tochka_page AS (
                SELECT o.rowid AS seq,t.received_at AS event_at
                FROM tochka_credited t JOIN payment_orders o ON o.order_id=t.order_id
                WHERE (t.received_at,o.rowid)<(:before_at,:before_seq)
                ORDER BY t.received_at DESC,o.rowid DESC LIMIT :take
            ), created_page AS (
                SELECT o.rowid AS seq,o.created_at AS event_at
                FROM payment_orders o
                JOIN personal_accounts a ON a.firm_id=o.firm_id
                LEFT JOIN payments p ON p.provider=o.provider AND p.ext_id=o.provider_payment_id AND p.firm_id=o.firm_id
                WHERE o.provider='yookassa' AND CAST(o.refunded_amount AS NUMERIC)=0
                  AND (o.credited_until IS NULL OR p.received_at IS NULL)
                  AND (o.created_at,o.rowid)<(:before_at,:before_seq)
                ORDER BY o.created_at DESC,o.rowid DESC LIMIT :take
            ), credited_page AS (
                SELECT o.rowid AS seq,p.received_at AS event_at
                FROM payments p
                JOIN payment_orders o ON p.provider=o.provider AND p.ext_id=o.provider_payment_id AND p.firm_id=o.firm_id
                JOIN personal_accounts a ON a.firm_id=o.firm_id
                WHERE p.provider='yookassa' AND o.credited_until IS NOT NULL
                  AND CAST(o.refunded_amount AS NUMERIC)=0 AND p.received_at IS NOT NULL
                  AND (p.received_at,o.rowid)<(:before_at,:before_seq)
                ORDER BY p.received_at DESC,o.rowid DESC LIMIT :take
            ), held_refunds AS (
                SELECT o.rowid AS seq,h.updated_at AS event_at
                FROM payment_review_holds h INDEXED BY idx_staff_refund_updated
                CROSS JOIN payment_orders o ON o.order_id=h.order_id
                JOIN personal_accounts a ON a.firm_id=o.firm_id
                WHERE o.provider='yookassa' AND CAST(o.refunded_amount AS NUMERIC)>0
                  AND (h.updated_at,o.rowid)<(:before_at,:before_seq)
                ORDER BY h.updated_at DESC,o.rowid DESC LIMIT :take
            ), other_refunds AS (
                SELECT o.rowid AS seq,COALESCE(o.observed_at,o.created_at) AS event_at
                FROM payment_orders o INDEXED BY idx_staff_refund_observed
                CROSS JOIN personal_accounts a ON a.firm_id=o.firm_id
                LEFT JOIN payment_review_holds h ON h.order_id=o.order_id
                WHERE o.provider='yookassa' AND CAST(o.refunded_amount AS NUMERIC)>0 AND h.order_id IS NULL
                  AND (COALESCE(o.observed_at,o.created_at),o.rowid)<(:before_at,:before_seq)
                ORDER BY COALESCE(o.observed_at,o.created_at) DESC,o.rowid DESC LIMIT :take
            ), recent AS (
                SELECT * FROM created_page UNION ALL SELECT * FROM credited_page
                UNION ALL SELECT * FROM held_refunds UNION ALL SELECT * FROM other_refunds UNION ALL SELECT * FROM tochka_page
                ORDER BY event_at DESC,seq DESC LIMIT :take
            ), recent_accounts AS (
                SELECT DISTINCT a.id AS account_id
                FROM recent r CROSS JOIN payment_orders o ON o.rowid=r.seq
                CROSS JOIN personal_accounts a ON a.firm_id=o.firm_id
            ), lease_summary AS (
                SELECT s.account_id,
                       MAX(p.lease_until) AS outstanding_lease_until,
                       MAX(CASE WHEN s.revoked_at IS NULL AND s.expires_at>:now
                                THEN p.lease_until END) AS active_lease_until
                FROM recent_accounts r CROSS JOIN account_sessions s ON s.account_id=r.account_id
                JOIN desktop_permits p ON p.token_hash=s.token_hash
                WHERE s.kind='desktop' AND p.released_at IS NULL AND p.lease_until>:now
                GROUP BY s.account_id
            )
            SELECT r.seq,r.event_at,a.id AS account_id,a.email,o.amount,o.currency,o.period_days,o.mode,o.provider,
                   CASE WHEN o.provider='tochka' THEN 'not_observed' ELSE 'unverified' END AS receipt_state,
                   o.created_at,p.received_at AS credited_at,o.credited_until,o.refunded_amount,
                   f.paid_until,f.id AS _firm_id,
                   CASE WHEN CAST(o.refunded_amount AS NUMERIC)>0 THEN 'refunded'
                        WHEN tc.order_id IS NOT NULL OR (o.provider='yookassa' AND o.credited_until IS NOT NULL AND p.received_at IS NOT NULL) THEN 'credited'
                        WHEN o.credited_until IS NOT NULL OR p.received_at IS NOT NULL
                          OR o.provider_status='succeeded' THEN 'reconciliation'
                        WHEN o.provider_status='canceled' THEN 'canceled'
                        ELSE 'pending' END AS payment_state,
                   EXISTS(SELECT 1 FROM payment_review_holds ph
                          WHERE ph.firm_id=f.id AND ph.resolved_at IS NULL) AS payment_review,
                   CASE WHEN f.status!='active' THEN 'blocked'
                        WHEN EXISTS(SELECT 1 FROM payment_review_holds ph
                                    WHERE ph.firm_id=f.id AND ph.resolved_at IS NULL) THEN 'review'
                        WHEN f.paid_until IS NULL OR strftime('%s',f.paid_until) IS NULL
                          OR CAST(strftime('%s',f.paid_until) AS INTEGER)<=:now THEN 'inactive'
                        WHEN ls.active_lease_until IS NOT NULL THEN 'issued'
                        WHEN ls.outstanding_lease_until IS NOT NULL THEN 'previous_session'
                        ELSE 'awaiting_desktop' END AS lease_state,
                   COALESCE(ls.active_lease_until,ls.outstanding_lease_until) AS lease_until
            FROM recent r JOIN payment_orders o ON o.rowid=r.seq
            JOIN personal_accounts a ON a.firm_id=o.firm_id
            JOIN firms f ON f.id=o.firm_id
            LEFT JOIN payments p ON p.provider=o.provider AND p.ext_id=o.provider_payment_id AND p.firm_id=o.firm_id
            LEFT JOIN tochka_credited tc ON tc.order_id=o.order_id
            LEFT JOIN lease_summary ls ON ls.account_id=a.id
            ORDER BY r.event_at DESC,r.seq DESC
        """,params).fetchall()
        page=rows[:limit]
        cursor={"before_at":page[-1]["event_at"],"before_seq":page[-1]["seq"]} if len(rows)>limit else None
        # The internal numeric rowid appears only in the pagination cursor.
        # No order IDs, payment method data, token hashes, identifiers, raw provider
        # responses, hold notes or signing material are selected or returned.
        events=[]
        for row in page:
            item={k:row[k] for k in row.keys() if k not in ("seq","_firm_id")}
            access=self._entitlement(row["_firm_id"],now)
            item["paid_until"]=_iso(access["effective_until"]) if access["effective_until"] else None
            if item["lease_state"] not in ("blocked","review") and not access["active"]:
                item["lease_state"]="inactive"
            item["payment_review"]=bool(item["payment_review"])
            events.append(item)
        return {"payments":events,"next":cursor}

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

    def change_report(self,staff,report_id,status,*,raw):
        if status not in ("reviewing","resolved"):
            raise ValueError("Недопустимый статус.")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            # A user row can remain enabled after logout, password/MFA reset
            # or expiry. Recheck the admitted token under the write lock.
            current=self.session(raw)
            if not current or current["id"]!=staff["id"] or current["role"] not in ("owner","support"):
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

    def owner_action(self,staff,account_id,data,*,raw):
        """Existing owner mutation with optional durable replay identity.

        A request with operation_id returns its original audited outcome; legacy
        callers retain their old payload and {"ok": true} response. Never replay
        before the authenticated session is rechecked under the write lock.
        """
        if staff["role"]!="owner":
            raise PermissionError()
        if type(account_id) is not int or not 1<=account_id<=2**63-1:
            raise ValueError("Аккаунт не найден.")
        if not isinstance(data,dict) or not isinstance(data.get("reason"),str) or data["reason"] not in REASONS:
            raise ValueError("Укажите основание.")
        payload=dict(data)
        operation_id=payload.pop("operation_id",None)
        if "operation_id" in data and (not isinstance(operation_id,str) or not OPERATION_ID.fullmatch(operation_id)):
            raise ValueError("Некорректный идентификатор операции.")
        action=payload.get("action")
        if action=="extend":
            if set(payload)!={"action","reason","days","expected_paid_until"} or type(payload["days"]) is not int or not 1<=payload["days"]<=365:
                raise ValueError("Некорректный срок.")
            expected=payload["expected_paid_until"]
            if expected is not None and (not isinstance(expected,str) or len(expected)>64):
                raise ValueError("Некорректный срок.")
        elif action in ("block","unblock"):
            if set(payload)!={"action","reason","expected_status"} or payload["expected_status"] not in ("active","blocked"):
                raise ValueError("Некорректный запрос.")
        else:
            raise ValueError("Неизвестное действие.")
        request_hash=None
        if operation_id is not None:
            canonical=json.dumps({"v":1,"staff_id":staff["id"],"account_id":account_id,"payload":payload},
                                 sort_keys=True,separators=(",",":"),ensure_ascii=True)
            request_hash=hashlib.sha256(canonical.encode("ascii")).hexdigest()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            # Recheck the actual authenticated session, not only the cached
            # account role. Concurrent revocation is serialized by SQLite.
            current=self.session(raw)
            if not current or current["id"]!=staff["id"] or current["role"]!="owner":
                raise PermissionError()
            if operation_id is not None:
                saved=self.db.execute(
                    "SELECT o.staff_id,o.account_id,o.request_hash,o.audit_id,"
                    "a.staff_id AS audit_staff,a.action,a.target,a.reason,a.before_value,a.after_value "
                    "FROM staff_license_operations o LEFT JOIN staff_audit a ON a.id=o.audit_id "
                    "WHERE o.operation_id=?",(operation_id,)).fetchone()
                if saved is not None:
                    if (saved["staff_id"]!=staff["id"] or saved["account_id"]!=account_id
                            or not isinstance(saved["request_hash"],str) or not DIGEST.fullmatch(saved["request_hash"])
                            or not hmac.compare_digest(saved["request_hash"],request_hash)
                            or saved["audit_staff"]!=staff["id"] or saved["action"]!=action
                            or saved["target"]!=str(account_id) or saved["reason"]!=payload["reason"]
                            or saved["before_value"]!=payload.get("expected_paid_until" if action=="extend" else "expected_status")
                            or (action=="extend" and not self.accounts.st._parse(saved["after_value"]))
                            or (action!="extend" and saved["after_value"]!=("blocked" if action=="block" else "active"))):
                        raise ValueError("Идентификатор операции уже занят.")
                    # Historic outcome, not a claim about the current entitlement.
                    result={"ok":True,"operation_id":operation_id,"audit_id":saved["audit_id"],
                            "before_value":saved["before_value"],"after_value":saved["after_value"]}
                    self.db.commit()
                    return result
            row=self.db.execute("SELECT f.id,f.status,f.paid_until FROM personal_accounts a JOIN firms f ON f.id=a.firm_id WHERE a.id=?",
                                (account_id,)).fetchone()
            if not row:
                raise ValueError("Аккаунт не найден.")
            # Staff cannot silently resolve a refund hold or enable automatic payment.
            if action in ("extend","unblock") and self.accounts.st.payment_review_pending(row["id"]):
                raise ValueError("Сначала завершите отдельную сверку возврата.")
            if action=="extend":
                before=row["paid_until"]
                if before!=payload["expected_paid_until"]:
                    raise ValueError("Срок изменился. Обновите кабинет.")
                now=datetime.fromtimestamp(self.now(),timezone.utc).replace(tzinfo=None)
                old_paid_until=self.accounts.st._parse(before)
                after=_iso(max(old_paid_until or now,now)+timedelta(days=payload["days"]))
                # Extending never unblocks a security hold or writes a fictitious payment.
                self.db.execute("UPDATE firms SET paid_until=? WHERE id=?",(after,row["id"]))
            else:
                before=row["status"]
                if before!=payload["expected_status"]:
                    raise ValueError("Статус изменился. Обновите кабинет.")
                after="blocked" if action=="block" else "active"
                self.db.execute("UPDATE firms SET status=? WHERE id=?",(after,row["id"]))
                if action=="block":
                    self.accounts.st._revoke_personal_consent_locked(row["id"],datetime.fromtimestamp(self.now(),timezone.utc).replace(tzinfo=None))
                    self.db.execute("UPDATE firms SET auto_renew=0 WHERE id=?",(row["id"],))
            audit_id=self.audit(staff["id"],action,account_id,payload["reason"],before,after)
            result={"ok":True}
            if operation_id is not None:
                self.db.execute("INSERT INTO staff_license_operations(operation_id,staff_id,account_id,request_hash,audit_id) "
                                "VALUES(?,?,?,?,?)",(operation_id,staff["id"],account_id,request_hash,audit_id))
                result.update(operation_id=operation_id,audit_id=audit_id,before_value=before,after_value=after)
            self.db.commit()
            return result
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

    def staff_read(view):
        @wraps(view)
        def admitted(*args,**kwargs):
            # Authorize and query data in one read snapshot. Revocation of an
            # already admitted read cannot retroactively retract its response.
            with staff._read_snapshot():
                return view(*args,**kwargs)
        return admitted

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
        if not trusted_origin(app.config["PUBLIC_BASE_URL"]):
            return fail("Недопустимый источник.",403)
        staff.logout(cookie_token())
        response=jsonify({"ok":True})
        response.delete_cookie(COOKIE,secure=True,httponly=True,samesite="Lax",path="/")
        return response

    @app.get("/api/staff/me")
    @staff_read
    def staff_me():
        user=auth()
        return jsonify({"email":user["email"],"role":user["role"]}) if user else fail("Требуется вход.",401)

    @app.get("/api/staff/accounts")
    @staff_read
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

    @app.get("/api/staff/payments")
    @staff_read
    def staff_payments():
        user=auth()
        if not user:
            return fail("Требуется вход.",401)
        if user["role"]!="owner":
            return fail("Недостаточно прав.",403)
        try:
            if set(request.args)-{"limit","before_at","before_seq"} or any(
                    len(request.args.getlist(k))!=1 for k in request.args):
                raise ValueError()
            limit=int(request.args.get("limit","30"))
            if not 1<=limit<=100:
                raise ValueError()
            before_at=request.args.get("before_at")
            before_seq=request.args.get("before_seq")
            if (before_at is None)!=(before_seq is None):
                raise ValueError()
            if before_at is None:
                before_at,before_seq="9999-12-31 23:59:59",2**63-1
            else:
                if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}",before_at):
                    raise ValueError()
                datetime.strptime(before_at,"%Y-%m-%d %H:%M:%S")
                before_seq=int(before_seq)
                if not 1<=before_seq<=2**63-1:
                    raise ValueError()
        except (ValueError,TypeError):
            return fail("Некорректная страница платежей.",400)
        return jsonify(staff.payment_events(user,before_at,before_seq,limit))

    @app.get("/api/staff/accounts/<int:account_id>")
    @staff_read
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
        raw=authenticated()
        user=staff.session(raw)
        if not user:
            return fail("Требуется вход.",401)
        if not trusted_origin(app.config["PUBLIC_BASE_URL"]):
            return fail("Недопустимый источник.",403)
        data=body()
        if set(data)!={"status"} or not isinstance(data["status"],str):
            return fail("Некорректный запрос.",400)
        try:
            staff.change_report(user,report_id,data["status"],raw=raw)
        except PermissionError:
            return fail("Недостаточно прав.",403)
        except ValueError as ex:
            return fail(str(ex),400)
        return jsonify({"ok":True})

    @app.post("/api/staff/accounts/<int:account_id>/license")
    def staff_license(account_id):
        raw=authenticated()
        user=staff.session(raw)
        if not user:
            return fail("Требуется вход.",401)
        if user["role"]!="owner":
            return fail("Недостаточно прав.",403)
        if not trusted_origin(app.config["PUBLIC_BASE_URL"]):
            return fail("Недопустимый источник.",403)
        try:
            result=staff.owner_action(user,account_id,body(),raw=raw)
        except PermissionError:
            return fail("Недостаточно прав.",403)
        except ValueError as ex:
            return fail(str(ex),409)
        return jsonify(result)

    @app.get("/api/staff/audit")
    @staff_read
    def staff_audit():
        user=auth()
        if not user:
            return fail("Требуется вход.",401)
        if user["role"]!="owner":
            return fail("Недостаточно прав.",403)
        rows=staff.db.execute("SELECT a.id,u.email,a.action,a.target,a.reason,a.before_value,a.after_value,a.created_at "
                              "FROM staff_audit a JOIN staff_users u ON u.id=a.staff_id ORDER BY a.id DESC LIMIT 100").fetchall()
        return jsonify({"audit":[dict(row) for row in rows]})
