"""Личный аккаунт: подтверждённая почта, пароль, trial и отзывные web-сессии.

Платёжная сторона временно использует внутренний firm_id (один аккаунт —
одна подписка); клиент не видит этот ID и не получает activation key.
Доставка почты внедряется отдельно через account_mailer(email, purpose, token);
без настроенного transport выдача challenge не включается.
"""
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime, timezone

from flask import jsonify, request
from werkzeug.security import check_password_hash, generate_password_hash
from .storage import ManualRenewalOnly
from .account_client_ip import account_client_ip
from .registration_acceptance import (AcceptanceError, SCHEMA as ACCEPTANCE_SCHEMA,
    require_acceptance, verify_reviewed_document_bytes, insert_verified_ordinary_account_locked)
from . import registration_contract_v2 as ContractV2
from . import public_free_registration as PublicFree

TRIAL_DAYS = 7
PRICE_RUB = "2000.00"  # New personal subscriptions; saved orders keep their exact amount.
PERIOD_DAYS = 30
PASSWORD_MIN = 12
PASSWORD_MAX = 128
CHALLENGE_TTL = 30 * 60
SESSION_TTL = 12 * 60 * 60
DESKTOP_TTL = 30 * 86400
OFFLINE_LEASE = 72 * 60 * 60
WINDOW = 15 * 60
LOGIN_FAILURES = 5

def _desktop_display_entitlement(entitlement, now):
    """Online display only; never used to grant or sign access."""
    phase = entitlement.get("subscription_kind")
    if phase not in ("trial", "paid", "inactive", "complimentary"):
        return {}
    try:
        def utc(value):
            if value is None:
                return None
            if value.tzinfo is not None:
                value = value.astimezone(timezone.utc).replace(tzinfo=None)
            return value.strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"display_entitlement": {
            "phase": phase,
            "trial_until": utc(entitlement.get("trial_until")),
            "effective_until": utc(entitlement.get("effective_until")),
            "observed_at": utc(datetime.fromtimestamp(now, timezone.utc)),
        }}
    except (AttributeError, TypeError, ValueError, OverflowError):
        return {}


ACCOUNT_SCHEMA = """
CREATE TABLE IF NOT EXISTS personal_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    firm_id INTEGER NOT NULL UNIQUE REFERENCES firms(id),
    created_at INTEGER NOT NULL,
    trial_until INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS account_challenges (
    token_hash TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK(purpose IN ('register','reset')),
    expires_at INTEGER NOT NULL,
    UNIQUE(email,purpose)
);
CREATE TABLE IF NOT EXISTS account_sessions (
    token_hash TEXT PRIMARY KEY,
    account_id INTEGER NOT NULL REFERENCES personal_accounts(id),
    kind TEXT NOT NULL CHECK(kind IN ('web','desktop')),
    expires_at INTEGER NOT NULL,
    revoked_at INTEGER
);
CREATE INDEX IF NOT EXISTS account_sessions_owner ON account_sessions(account_id);
CREATE TABLE IF NOT EXISTS desktop_permits (
    token_hash TEXT PRIMARY KEY REFERENCES account_sessions(token_hash) ON DELETE CASCADE,
    install_id TEXT NOT NULL,
    lease_until INTEGER NOT NULL DEFAULT 0,
    released_at INTEGER
);
CREATE INDEX IF NOT EXISTS desktop_permits_live ON desktop_permits(lease_until,released_at);

CREATE TABLE IF NOT EXISTS account_throttle (
    subject TEXT PRIMARY KEY,
    hits INTEGER NOT NULL,
    window_started INTEGER NOT NULL,
    locked_until INTEGER NOT NULL
);
"""


class AuthError(ValueError):
    pass


class DesktopTransferRequired(AuthError):
    """Authenticated PC conflict; no session has been revoked or issued."""
    pass


def _digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_email(value):
    # Один ASCII local-part и IDNA-домен, без комментариев/адресов отображения.
    # SMTPUTF8 local-parts пока не поддерживаются явно.
    if not isinstance(value, str) or len(value) > 254:
        raise AuthError("Некорректный адрес электронной почты.")
    value = value.strip()
    if value.count("@") != 1:
        raise AuthError("Некорректный адрес электронной почты.")
    local, domain = value.rsplit("@", 1)
    if (not 1 <= len(local) <= 64 or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+", local)
            or local.startswith(".") or local.endswith(".") or ".." in local):
        raise AuthError("Некорректный адрес электронной почты.")
    try:
        domain = domain.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise AuthError("Некорректный адрес электронной почты.") from None
    labels = domain.split(".")
    if len(labels) < 2 or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels):
        raise AuthError("Некорректный адрес электронной почты.")
    result = local.lower() + "@" + domain
    if len(result) > 254:
        raise AuthError("Некорректный адрес электронной почты.")
    return result


def _password(value):
    if (not isinstance(value, str) or not PASSWORD_MIN <= len(value) <= PASSWORD_MAX
            or len(value.encode("utf-8", errors="replace")) > 256 or "\0" in value):
        raise AuthError("Пароль должен содержать 12–128 символов (не более 256 байт).")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise AuthError("Некорректный пароль.") from None
    return value


def _token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", value):
        raise AuthError("Недействительный или просроченный токен.")
    return _digest(value)


class Accounts:
    def __init__(self, storage, clock=None, *, owner_email_fingerprint=None,
                 owner_enrollment_restricted=False):
        if type(owner_enrollment_restricted) is not bool:
            raise ValueError("Invalid owner registration policy")
        if owner_email_fingerprint is not None and not callable(owner_email_fingerprint):
            raise ValueError("Invalid private owner fingerprint provider")
        self.st = storage
        self.clock = clock or time.time
        self._owner_email_fingerprint = owner_email_fingerprint
        self._owner_enrollment_restricted = owner_enrollment_restricted
        self._ordinary_policy = None
        self._ordinary_policy_documents = None
        self._ordinary_invite = None
        self._ordinary_public_guard = None
        self._ordinary_public_release = None
        self.db.executescript(ACCOUNT_SCHEMA)
        self.dummy_hash = generate_password_hash(secrets.token_urlsafe(32), method="scrypt")

    def configure_owner_enrollment(self, owner_email_fingerprint=None):
        """Trusted stage composition only. No request parameter or public route."""
        if owner_email_fingerprint is not None and not callable(owner_email_fingerprint):
            raise ValueError("Invalid private owner fingerprint provider")
        self._owner_enrollment_restricted = True
        self._owner_email_fingerprint = owner_email_fingerprint
        self._ordinary_policy = None
        self._ordinary_policy_documents = None
        self._ordinary_invite = None
        self._ordinary_public_guard = None
        self._ordinary_public_release = None

    def configure_ordinary_registration(self, policy, *, offer_bytes, consent_bytes):
        """Trusted startup composition only. No request path enables signup.

        Closed owner enrollment cannot be opened this way. An explicit reviewed
        policy and matching UTF-8 document bytes are required; restart with a
        reviewed replacement if policy changes. This only prepares ordinary
        registration; external admission remains a separate release decision.
        """
        if self._owner_enrollment_restricted or self._ordinary_policy is not None:
            raise ValueError("Ordinary registration configuration is not available")
        if (self._ordinary_invite is None and self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ordinary_pilot_invite'").fetchone()):
            raise ValueError("Closed pilot admission must not become public registration")
        self._install_ordinary_registration(policy,offer_bytes=offer_bytes,consent_bytes=consent_bytes)

    def _install_ordinary_registration(self, policy, *, offer_bytes, consent_bytes):
        # Shared trusted composition, not reachable from an HTTP request.
        checked = verify_reviewed_document_bytes(policy, offer_bytes, consent_bytes)
        if max(len(offer_bytes), len(consent_bytes)) > 256 * 1024:
            raise AcceptanceError("Reviewed documents too large")
        try:
            documents = (offer_bytes.decode("utf-8"), consent_bytes.decode("utf-8"))
        except UnicodeDecodeError as ex:
            raise AcceptanceError("Reviewed documents must be UTF-8") from ex
        if self.db.in_transaction:
            raise ValueError("Configure ordinary registration only at startup")
        self.db.execute(ACCEPTANCE_SCHEMA)
        self.db.commit()
        self._ordinary_policy_documents = documents
        self._ordinary_policy = checked

    def configure_invited_ordinary_registration(self, policy, *, offer_bytes, consent_bytes,
                                                fingerprint, expected_digest, expires_at, availability_guard=None):
        """Explicit private registration-only composition, never public signup.

        Only a single operator-chosen, keyed email digest can register. The
        caller must supply reviewed documents and a trusted private fingerprint
        provider; neither is HTTP data. The durable singleton cannot be replaced.
        """
        verify_reviewed_document_bytes(policy,offer_bytes,consent_bytes)
        self._reserve_registration_invite(fingerprint=fingerprint, expected_digest=expected_digest,
                                          expires_at=expires_at, availability_guard=availability_guard)
        self._ordinary_invite=(fingerprint,expected_digest,expires_at)
        self.configure_ordinary_registration(policy,offer_bytes=offer_bytes,consent_bytes=consent_bytes)
        self._ordinary_public_guard = availability_guard

    def configure_invited_contract_registration(self, policy, *, terms_bytes, privacy_notice_bytes,
                                                 fingerprint, expected_digest, expires_at, availability_guard=None):
        """Explicit private V2 composition, no public or legacy-consent fallback."""
        if self._owner_email_fingerprint is not None:
            raise ValueError("V2 registration cannot use owner enrollment authority")
        documents = ContractV2.documents(policy, terms_bytes=terms_bytes,
                                         privacy_notice_bytes=privacy_notice_bytes)
        self._reserve_registration_invite(fingerprint=fingerprint, expected_digest=expected_digest,
                                          expires_at=expires_at, availability_guard=availability_guard,
                                          schemas=ContractV2.SCHEMA)
        self._ordinary_invite=(fingerprint,expected_digest,expires_at)
        self._ordinary_policy_documents = documents
        self._ordinary_policy = policy
        self._ordinary_public_guard = availability_guard

    def configure_public_contract_registration(self, release, *, terms_bytes, privacy_notice_bytes):
        """Operator-only FREE signup after an accepted V2 singleton pilot."""
        if (type(release) is not PublicFree.Release or self._owner_enrollment_restricted
                or self._owner_email_fingerprint is not None or self._ordinary_policy is not None
                or self._ordinary_invite is not None or self._ordinary_public_guard is not None
                or self._ordinary_public_release is not None or self.db.in_transaction):
            raise ValueError("Invalid public registration composition")
        documents = ContractV2.documents(release.policy, terms_bytes=terms_bytes,
                                         privacy_notice_bytes=privacy_notice_bytes)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            PublicFree.approve_locked(self, release)
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        self._ordinary_policy = release.policy
        self._ordinary_policy_documents = documents
        self._ordinary_public_release = release
        self._ordinary_public_guard = lambda: PublicFree.available(self,release)

    def _reserve_registration_invite(self, *, fingerprint, expected_digest, expires_at,
                                     availability_guard, schemas=()):
        if (self._owner_enrollment_restricted or self._ordinary_policy is not None
                or not callable(fingerprint) or (availability_guard is not None and not callable(availability_guard))
                or not isinstance(expected_digest,str)
                or not re.fullmatch(r"[a-f0-9]{64}",expected_digest)
                or type(expires_at) is not int or not self.now() < expires_at <= self.now()+86400
                or self.db.in_transaction):
            raise ValueError("Invalid invited registration configuration")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute("""CREATE TABLE IF NOT EXISTS ordinary_pilot_invite (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), email_digest TEXT NOT NULL,
                expires_at INTEGER NOT NULL, consumed_account INTEGER REFERENCES personal_accounts(id))""")
            row=self.db.execute("SELECT email_digest,expires_at,consumed_account FROM ordinary_pilot_invite WHERE singleton=1").fetchone()
            if row is None:
                self.db.execute("INSERT INTO ordinary_pilot_invite VALUES(1,?,?,NULL)",(expected_digest,expires_at))
            elif (row[0],row[1])!=(expected_digest,expires_at):
                raise ValueError("Pilot invitation cannot be replaced")
            for statement in schemas:
                self.db.execute(statement)
            self.db.commit()
        except BaseException:
            self.db.rollback(); raise

    def _invited_ordinary_locked(self,email,now):
        if self._ordinary_public_guard is not None and not self._ordinary_public_guard():
            return False
        if self._ordinary_invite is None:
            return True
        try:
            fingerprint,digest,expires_at=self._ordinary_invite
            row=self.db.execute("SELECT email_digest,expires_at,consumed_account FROM ordinary_pilot_invite WHERE singleton=1").fetchone()
            derived=fingerprint(email)
            return bool(row and row[2] is None and (row[0],row[1])==(digest,expires_at)
                        and now<expires_at and isinstance(derived,str) and hmac.compare_digest(derived,digest))
        except Exception:
            return False

    def registration_policy_preview(self):
        if (self._owner_enrollment_restricted or self._ordinary_policy is None
                or (self._ordinary_public_guard is not None and not self._ordinary_public_guard())):
            return None
        p = self._ordinary_policy
        if type(p) is ContractV2.ContractPolicy:
            return ContractV2.preview(p, self._ordinary_policy_documents)
        return {key: {"version": getattr(p, key + "_version"),
                      "sha256": getattr(p, key + "_sha256"), "text": document}
                for key, document in zip(("offer", "consent"), self._ordinary_policy_documents)}

    def _require_ordinary_acceptance(self, acceptance):
        try:
            if type(self._ordinary_policy) is ContractV2.ContractPolicy:
                return ContractV2.require_acceptance(self._ordinary_policy, acceptance)
            return require_acceptance(self._ordinary_policy, acceptance)
        except AcceptanceError as ex:
            raise AuthError("Необходимо ознакомиться с действующими документами и подтвердить их отдельно.") from ex

    def _restricted_owner_fingerprint_locked(self, email, now):
        """Return the matching pending digest, otherwise deny generically."""
        if self._owner_email_fingerprint is None:
            return None
        try:
            from .owner_complimentary import has_pending_authorization_locked
            digest = self._owner_email_fingerprint(email)
            if has_pending_authorization_locked(self.db, email_fingerprint=digest, now=now):
                return digest
        except Exception:
            # Missing/invalid private authority cannot enable public registration.
            return None
        return None

    @property
    def db(self):
        return self.st.conn

    def now(self):
        return int(self.clock())

    def _account(self, email):
        return self.db.execute("SELECT * FROM personal_accounts WHERE email=?", (email,)).fetchone()

    def _throttle(self, subject):
        return self.db.execute("SELECT * FROM account_throttle WHERE subject=?", (_digest(subject),)).fetchone()

    def _locked(self, subject, now):
        row = self._throttle(subject)
        return bool(row and row["locked_until"] > now)

    def _bump(self, subject, limit, now, window=WINDOW):
        """Вызывать внутри BEGIN IMMEDIATE. Возвращает True для исходно разрешённой попытки."""
        key = _digest(subject)
        old = self._throttle(subject)
        if old and old["locked_until"] > now:
            return False
        reset = not old or old["window_started"] + window <= now or old["locked_until"] > 0
        hits = 1 if reset else old["hits"] + 1
        start = now if reset else old["window_started"]
        locked = now + window if hits >= limit else 0
        self.db.execute(
            "INSERT INTO account_throttle(subject,hits,window_started,locked_until) VALUES(?,?,?,?) "
            "ON CONFLICT(subject) DO UPDATE SET hits=excluded.hits,window_started=excluded.window_started,"
            "locked_until=excluded.locked_until", (key, hits, start, locked))
        return True

    def _reserve(self, subject, limit, *, public_registration=False):
        now = self.now()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if public_registration:
                now = self.now()
                if (self._ordinary_public_release is None or self._ordinary_public_guard is None
                        or not self._ordinary_public_guard()
                        or not PublicFree.reserve_locked(self.db,names=("verify-attempt",),now=now)):
                    self.db.commit()
                    return False
            self.db.execute("DELETE FROM account_throttle WHERE window_started < ? AND locked_until <= ?",
                            (now - 2*WINDOW, now))
            allowed = self._bump(subject, limit, now)
            self.db.commit()
            return allowed
        except BaseException:
            self.db.rollback()
            raise

    def challenge(self, email, purpose, ip, *, acceptance=None):
        if purpose not in ("register", "reset"):
            raise AuthError("Некорректная операция.")
        restricted = self._owner_enrollment_restricted and purpose == "register"
        if purpose == "register" and not restricted:
            if self._ordinary_policy is None:
                return None  # generic response, no email/challenge/throttle writes
            self._require_ordinary_acceptance(acceptance)
        try:
            email = normalize_email(email)
        except AuthError:
            if restricted:
                return None
            raise
        now = self.now()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if restricted:
                now = self.now()
                if not self._restricted_owner_fingerprint_locked(email, now) or self._account(email):
                    self.db.commit()
                    return None
            if purpose == "register" and not restricted and not self._invited_ordinary_locked(email, self.now()):
                self.db.commit()
                return None
            public_registration = purpose == "register" and self._ordinary_public_release is not None
            if public_registration:
                now = self.now()
                if not PublicFree.reserve_locked(self.db,names=("challenge-attempt",),now=now):
                    self.db.commit()
                    return None
                self.db.execute("DELETE FROM account_throttle WHERE window_started < ? AND locked_until <= ?",
                                (now - 2*WINDOW, now))
            # Лимит адреса и IP учитывается независимо от существования аккаунта.
            challenge_scope = "public-register:challenge:" if public_registration else "challenge:"
            a = self._bump(challenge_scope + "ip:" + ip, 20, now)
            b = self._bump(challenge_scope + "email:" + email, 3, now) if a else False
            existing = self._account(email)
            self.db.execute("DELETE FROM account_challenges WHERE expires_at <= ?", (now,))
            if not (a and b) or (purpose == "register" and existing) or (purpose == "reset" and not existing):
                self.db.commit()
                return None
            if public_registration and not PublicFree.reserve_locked(self.db,names=("mail-hour","mail-day"),now=now):
                self.db.commit()
                return None
            raw = secrets.token_urlsafe(32)
            self.db.execute("DELETE FROM account_challenges WHERE email=? AND purpose=?", (email, purpose))
            digest = _digest(raw)
            self.db.execute("INSERT INTO account_challenges(token_hash,email,purpose,expires_at) VALUES(?,?,?,?)",
                            (digest, email, purpose, now + CHALLENGE_TTL))
            if purpose == "register" and not restricted and type(self._ordinary_policy) is ContractV2.ContractPolicy:
                try:
                    ContractV2.bind_challenge_locked(self.db, token_hash=digest, policy=self._ordinary_policy,
                                                      acceptance=acceptance, now=now)
                    if public_registration:
                        PublicFree.bind_challenge_locked(self.db,token_hash=digest,release=self._ordinary_public_release)
                except AcceptanceError as ex:
                    raise AuthError("Действующие условия регистрации изменились.") from ex
            self.db.commit()
            return email, raw
        except BaseException:
            self.db.rollback()
            raise

    def complete_challenge(self, raw, password, purpose, ip, *, acceptance=None):
        restricted = self._owner_enrollment_restricted and purpose == "register"
        if purpose == "register" and not restricted:
            self._require_ordinary_acceptance(acceptance)
        if restricted:
            digest = _token(raw)
            # Do not mutate throttles, challenges, firms or accounts for a
            # nonmatching/stale registration attempt, even an old valid token.
            self.db.execute("BEGIN IMMEDIATE")
            try:
                now = self.now()
                found = self.db.execute(
                    "SELECT * FROM account_challenges WHERE token_hash=? AND purpose=? AND expires_at>?",
                    (digest, purpose, now)).fetchone()
                if (not found or not self._restricted_owner_fingerprint_locked(found["email"], now)
                        or self._account(found["email"])):
                    raise AuthError("Недействительный или просроченный токен.")
                self.db.commit()
            except BaseException:
                self.db.rollback()
                raise
            password = _password(password)
        else:
            public_registration = purpose=="register" and self._ordinary_public_release is not None
            scope = "public-register:complete:ip:" if public_registration else "complete:ip:"
            if not self._reserve(scope + ip, 30, public_registration=public_registration):
                raise AuthError("Слишком много попыток. Повторите позже.")
            digest = _token(raw)
            password = _password(password)
            now = self.now()
            found = self.db.execute(
                "SELECT * FROM account_challenges WHERE token_hash=? AND purpose=? AND expires_at>?",
                (digest, purpose, now)).fetchone()
            if not found:
                raise AuthError("Недействительный или просроченный токен.")
        hashed = generate_password_hash(password, method="scrypt")
        self.db.execute("BEGIN IMMEDIATE")
        try:
            now = self.now()
            row = self.db.execute(
                "SELECT * FROM account_challenges WHERE token_hash=? AND purpose=? AND expires_at>?",
                (digest, purpose, now)).fetchone()
            if not row:
                raise AuthError("Недействительный или просроченный токен.")
            email = row["email"]
            account = self._account(email)
            owner_digest = None
            if restricted:
                owner_digest = self._restricted_owner_fingerprint_locked(email, now)
                if not owner_digest or account:
                    raise AuthError("Недействительный или просроченный токен.")
                if not self._bump("complete:ip:" + ip, 30, now):
                    raise AuthError("Слишком много попыток. Повторите позже.")
            if purpose == "register":
                if not restricted and not self._invited_ordinary_locked(email,now):
                    raise AuthError("Недействительный или просроченный токен.")
                if account:
                    raise AuthError("Недействительный или просроченный токен.")
                is_contract = not restricted and type(self._ordinary_policy) is ContractV2.ContractPolicy
                if is_contract:
                    try:
                        ContractV2.require_challenge_locked(self.db, token_hash=digest, policy=self._ordinary_policy)
                        if self._ordinary_public_release is not None:
                            PublicFree.require_challenge_locked(self.db,token_hash=digest,release=self._ordinary_public_release)
                        elif PublicFree.challenge_record_exists(self.db,digest):
                            raise AcceptanceError("Public challenge cannot be accepted by private registration")
                    except AcceptanceError as ex:
                        raise AuthError("Условия регистрации изменились. Запросите новое письмо.") from ex
                elif ContractV2.challenge_record_exists(self.db, digest):
                    raise AuthError("Условия регистрации изменились. Запросите новое письмо.")
                # Trial стартует только после проверки владения почтой; создание подписки и аккаунта атомарно.
                firm_id = self.st._create_firm_locked(
                    "Личная подписка", seats=1, days=TRIAL_DAYS, lock_mode="hard",
                    period_days=PERIOD_DAYS, price=PRICE_RUB,
                    now=datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
                if restricted:
                    inserted = self.db.execute("INSERT INTO personal_accounts(email,password_hash,firm_id,created_at,trial_until) "
                                                "VALUES(?,?,?,?,?)", (email, hashed, firm_id, now, now + TRIAL_DAYS*86400))
                    account_id = inserted.lastrowid
                elif is_contract:
                    account_id = ContractV2.insert_verified_contract_account_locked(self.db,
                        policy=self._ordinary_policy, acceptance=acceptance, token_hash=digest, email=email,
                        hashed_password=hashed, firm_id=firm_id, now=now, trial_until=now + TRIAL_DAYS*86400)
                    if self._ordinary_public_release is not None:
                        PublicFree.record_account_locked(self.db,account_id=account_id,
                                                         release=self._ordinary_public_release,now=now)
                else:
                    account_id = insert_verified_ordinary_account_locked(self.db,
                        policy=self._ordinary_policy, acceptance=acceptance, email=email,
                        hashed_password=hashed, firm_id=firm_id, now=now, trial_until=now + TRIAL_DAYS*86400)
                if not restricted and self._ordinary_invite is not None:
                    changed=self.db.execute("UPDATE ordinary_pilot_invite SET consumed_account=? WHERE singleton=1 AND consumed_account IS NULL",(account_id,)).rowcount
                    if changed != 1:
                        raise AuthError("Недействительный или просроченный токен.")
                if self._owner_email_fingerprint is not None:
                    from .owner_complimentary import bind_verified_registration_locked
                    bound = bind_verified_registration_locked(
                        self.db, email_fingerprint=owner_digest if restricted else self._owner_email_fingerprint(email),
                        account_id=account_id, firm_id=firm_id, created_at=now, now=now)
                    if restricted and not bound:
                        raise AuthError("Недействительный или просроченный токен.")
            elif purpose == "reset":
                if not account:
                    raise AuthError("Недействительный или просроченный токен.")
                self.db.execute("UPDATE personal_accounts SET password_hash=? WHERE id=?", (hashed, account["id"]))
                self.db.execute("UPDATE account_sessions SET revoked_at=? WHERE account_id=? AND revoked_at IS NULL",
                                (now, account["id"]))
                self.db.execute("DELETE FROM account_throttle WHERE subject=?", (_digest("login:email:" + email),))
            else:
                raise AuthError("Некорректная операция.")
            self.db.execute("DELETE FROM account_challenges WHERE email=? AND purpose=?", (email, purpose))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def login(self, email, password, ip, kind="web", install_id=None, *, transfer=False):
        if kind == "desktop":
            self.validate_install_id(install_id)
            if type(transfer) is not bool:
                raise AuthError("Некорректное подтверждение переноса лицензии.")
        elif kind != "web":
            raise AuthError("Некорректный тип сессии.")
        now = self.now()
        if not self._reserve("login:ip:" + ip, 60):
            return None, True
        try:
            email = normalize_email(email)
        except AuthError:
            return None, False
        if self._locked("login:email:" + email, now):
            return None, True
        account = self._account(email)
        check_hash = account["password_hash"] if account else self.dummy_hash
        try:
            password = _password(password)
            valid = check_password_hash(check_hash, password)
        except (AuthError, ValueError):
            # Считаем даже примитивные неверные пароли (короткие, неправильный тип).
            valid = False
        self.db.execute("BEGIN IMMEDIATE")
        try:
            now = self.now()
            # Перепроверка состояния после дорогого хеша: reset мог сменить пароль.
            fresh = self._account(email)
            if self._locked("login:email:" + email, now):
                self.db.commit()
                return None, True
            if not valid or not account or not fresh or fresh["password_hash"] != check_hash:
                self._bump("login:email:" + email, LOGIN_FAILURES, now)
                self.db.commit()
                return None, False
            # Check under the same BEGIN IMMEDIATE that creates/revokes sessions.
            # A normal sign-in on another PC may not surprise the current owner.
            if kind == "desktop" and not transfer:
                other = self.db.execute(
                    "SELECT 1 FROM account_sessions s JOIN desktop_permits p ON p.token_hash=s.token_hash "
                    "WHERE s.account_id=? AND s.kind='desktop' AND s.revoked_at IS NULL "
                    "AND s.expires_at>? AND p.released_at IS NULL AND p.install_id<>? LIMIT 1",
                    (fresh["id"], now, install_id)).fetchone()
                if other:
                    raise DesktopTransferRequired("На другом компьютере есть действующий сеанс.")
            self.db.execute("DELETE FROM account_throttle WHERE subject=?", (_digest("login:email:" + email),))
            self.db.execute("DELETE FROM account_sessions WHERE expires_at <= ?", (now,))
            token = secrets.token_urlsafe(32)
            digest = _digest(token)
            if kind == "desktop":
                # Новый вход отзывает старые токены, но не уничтожает срок уже
                # выданного офлайн-разрешения. Новый ПК ждёт подтверждения выхода
                # старого или истечения этого срока.
                self.db.execute("UPDATE account_sessions SET revoked_at=? "
                                "WHERE account_id=? AND kind='desktop' AND revoked_at IS NULL",
                                (now, fresh["id"]))
            self.db.execute("INSERT INTO account_sessions(token_hash,account_id,kind,expires_at) VALUES(?,?,?,?)",
                            (digest, fresh["id"], kind, now + (DESKTOP_TTL if kind == "desktop" else SESSION_TTL)))
            if kind == "desktop":
                self.db.execute("INSERT INTO desktop_permits(token_hash,install_id) VALUES(?,?)",
                                (digest, install_id))
            self.db.commit()
            return token, False
        except BaseException:
            self.db.rollback()
            raise

    @staticmethod
    def validate_install_id(value):
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", value):
            raise AuthError("Некорректный идентификатор компьютера.")
        return value

    def _desktop(self, digest, install_id):
        return self.db.execute(
            "SELECT s.account_id,s.expires_at,s.revoked_at,p.lease_until,p.released_at,a.firm_id "
            "FROM account_sessions s JOIN desktop_permits p ON p.token_hash=s.token_hash "
            "JOIN personal_accounts a ON a.id=s.account_id "
            "WHERE s.kind='desktop' AND s.token_hash=? AND p.install_id=?", (digest, install_id)).fetchone()

    def desktop_payment_owner(self, raw, install_id):
        """A valid desktop session may check its own payment even with no paid lease."""
        install_id = self.validate_install_id(install_id)
        row = self._desktop(_token(raw), install_id)
        if not row:
            raise AuthError("Сессия не авторизована.")
        if (row["revoked_at"] is not None or row["expires_at"] <= self.now()
                or row["released_at"] is not None):
            return None
        return row

    @staticmethod
    def _iso_time(moment):
        return datetime.fromtimestamp(moment, timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    def desktop_lease(self, raw, install_id):
        """Выдать подписанный lease только одному ПК. Не доверяет установке из произвольного запроса."""
        from . import keys as KEYS
        install_id = self.validate_install_id(install_id)
        digest = _token(raw)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            now = self.now()
            row = self._desktop(digest, install_id)
            if not row:
                raise AuthError("Сессия не авторизована.")
            if row["revoked_at"] is not None or row["expires_at"] <= now or row["released_at"] is not None:
                self.db.commit()
                return {"state": "replaced", "release_required": row["released_at"] is None
                        and row["lease_until"] > now}
            firm = self.st.firm(row["firm_id"])
            entitlement = self.st.personal_entitlement(row["firm_id"], datetime.fromtimestamp(now, timezone.utc).replace(tzinfo=None))
            paid = entitlement["effective_until"]
            complimentary = entitlement["subscription_kind"] == "complimentary"
            # An indefinite business grant has a finite operational signed ceiling.
            # Never write an invented billing period to the firm/payment ledger.
            paid_end = now + OFFLINE_LEASE if complimentary else (
                int(paid.replace(tzinfo=timezone.utc).timestamp()) if paid else 0)
            if not entitlement["active"]:
                self.db.commit()
                return {"state": "subscription_inactive", "paid_until": paid.strftime("%Y-%m-%d %H:%M:%S") if paid else None,
                        **_desktop_display_entitlement(entitlement, now)}
            blocker = self.db.execute(
                "SELECT MAX(p.lease_until) FROM desktop_permits p JOIN account_sessions s ON s.token_hash=p.token_hash "
                "WHERE s.account_id=? AND p.token_hash!=? AND p.released_at IS NULL AND p.lease_until>?",
                (row["account_id"], digest, now)).fetchone()[0]
            if blocker:
                self.db.commit()
                return {"state": "waiting_for_previous", "wait_until": self._iso_time(blocker),
                        "retry_after": min(30, max(1, blocker - now))}
            # Session TTL продлевается онлайн; подписанный офлайн-lease всегда ограничен оплатой и 72 часами.
            until = min(now + OFFLINE_LEASE, paid_end)
            token_expiry = now + DESKTOP_TTL
            self.db.execute("UPDATE account_sessions SET expires_at=? WHERE token_hash=?", (token_expiry, digest))
            self.db.execute("UPDATE desktop_permits SET lease_until=MAX(lease_until,?) WHERE token_hash=?", (until, digest))
            payload = {"format": "courtmon-license/1", "account_kind": "personal",
                       "firm": "Личная подписка", "install_id": install_id,
                       "session_tag": digest, "paid_until": self._iso_time(paid_end) if complimentary else paid.strftime("%Y-%m-%d %H:%M:%S"),
                       "status": "active",
                       "issued_at": self._iso_time(now), "lease_until": self._iso_time(until),
                       "lock_mode": "hard", "tariff": {"blocks": [], "seats": 1, "period_days": PERIOD_DAYS},
                       "nonce": secrets.token_hex(8)}
            license_blob = KEYS.sign_license(payload)
            self.db.commit()
            return {"state": "active", "license": license_blob, "lease_until": payload["lease_until"],
                    **_desktop_display_entitlement(entitlement, now)}
        except BaseException:
            self.db.rollback()
            raise

    def desktop_revoke(self, raw, install_id):
        """Отзыв локального выхода без заявления, что фоновые задачи уже остановились."""
        install_id = self.validate_install_id(install_id)
        digest = _token(raw)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if not self._desktop(digest, install_id):
                raise AuthError("Сессия не авторизована.")
            self.db.execute("UPDATE account_sessions SET revoked_at=COALESCE(revoked_at,?) WHERE token_hash=?",
                            (self.now(), digest))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def desktop_release(self, raw, install_id):
        """Подтверждение клиента после остановки фоновой работы и удаления локального permit.
        Принимается для отозванной сессии, но только с её собственным токеном и install_id.
        """
        install_id = self.validate_install_id(install_id)
        digest = _token(raw)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self._desktop(digest, install_id)
            if not row:
                raise AuthError("Сессия не авторизована.")
            now = self.now()
            self.db.execute("UPDATE desktop_permits SET released_at=COALESCE(released_at,?) WHERE token_hash=?",
                            (now, digest))
            self.db.execute("UPDATE account_sessions SET revoked_at=COALESCE(revoked_at,?) WHERE token_hash=?",
                            (now, digest))
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise

    def session(self, raw):
        try:
            digest = _token(raw)
        except AuthError:
            return None
        return self.db.execute(
            "SELECT a.id,a.email,a.firm_id,a.trial_until,s.kind,s.expires_at FROM account_sessions s "
            "JOIN personal_accounts a ON a.id=s.account_id "
            "WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>? AND s.kind='web'",
            (digest, self.now())).fetchone()

    def logout(self, raw):
        try:
            digest = _token(raw)
        except AuthError:
            return
        self.db.execute("UPDATE account_sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                        (self.now(), digest))
        self.db.commit()

    def profile(self, account):
        firm = self.st.firm(account["firm_id"])
        entitlement = self.st.personal_entitlement(firm["id"], datetime.fromtimestamp(self.now(), timezone.utc).replace(tzinfo=None))
        paid = entitlement["effective_until"]
        trial = entitlement["trial_until"]
        review = self.st.payment_review_pending(firm["id"])
        active = entitlement["active"]
        tariff = json.loads(firm["tariff"])
        legacy_consent = self.st.legacy_personal_renew_consent(firm)
        result = {"email": account["email"], "trial_until": trial.replace(tzinfo=timezone.utc).isoformat() if trial else None,
                "trial_status": entitlement["trial_status"],
                "trial_active": entitlement["trial_status"] == "active",
                "trial_payment_allowed": entitlement["trial_payment_allowed"],
                "subscription_kind": entitlement["subscription_kind"],
                "paid_until": paid.replace(tzinfo=timezone.utc).isoformat() if paid else None,
                "active": active, "payment_review": review, "price_rub": str(tariff.get("price", PRICE_RUB)),
                "period_days": tariff.get("period_days", PERIOD_DAYS), "unlimited_cases": True,
                "auto_renew": False, "auto_renew_allowed": False,
                "legacy_auto_renew_consent": legacy_consent,
                "saved_payment_method": bool(self.st.valid_payment_method_id(firm["saved_payment_method_id"]) and firm.get("saved_payment_method_type")=="sbp"),
                "next_charge_at": None}
        from .versioned_tariff import cabinet_tariff_preview
        preview=cabinet_tariff_preview(self.db,datetime.fromtimestamp(self.now(),timezone.utc).strftime("%Y-%m-%d %H:%M:%S"))
        if preview is not None:
            result.update(price_rub=preview["price_rub"],period_days=preview["period_days"],
                          tariff_preview=preview, new_checkout_available=False,
                          next_charge_at=None)
        return result



def register_accounts(app, storage, mailer=None, clock=None):
    service = Accounts(storage, clock=clock)
    app.config["ACCOUNTS"] = service

    def ip():
        return account_client_ip()

    def body():
        request.max_content_length = 8 * 1024
        value = request.get_json(silent=True)
        return value if isinstance(value, dict) else {}

    def auth():
        header = request.headers.get("Authorization", "")
        if not header.startswith("Bearer ") or len(header) > 100:
            return ""
        return header[7:]

    from .web_auth import (authenticated_token, browser_token, trusted_origin,
                           set_browser_cookie, clear_browser_cookie)

    @app.after_request
    def account_no_store(response):
        if request.path.startswith("/api/account/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def send_challenge(purpose):
        data = body()
        if purpose == "register" and data == {"policy_preview": True} and data["policy_preview"] is True:
            preview = service.registration_policy_preview()
            if not preview:
                return jsonify({"error": "Регистрация сейчас недоступна."}), 503
            return jsonify({"registration_policy": preview})
        if mailer is None:
            return jsonify({"error": "Подтверждение почты пока не настроено."}), 503
        try:
            result = service.challenge(data.get("email"), purpose, ip(), acceptance=data.get("acceptance"))
        except AuthError as ex:
            return jsonify({"error": str(ex)}), 400
        if result:
            try:
                mailer(result[0], purpose, result[1])
            except Exception:
                # Не выдаём адрес, токен или текст исключения наружу.
                app.logger.warning("Account challenge delivery failed.")
        return jsonify({"ok": True, "message": "Если действие доступно, письмо будет отправлено."}), 202

    @app.post("/api/account/register")
    def account_register():
        return send_challenge("register")

    @app.post("/api/account/reset")
    def account_reset():
        return send_challenge("reset")

    def complete(purpose):
        data = body()
        try:
            service.complete_challenge(data.get("token"), data.get("password"), purpose, ip(), acceptance=data.get("acceptance"))
        except AuthError as ex:
            return jsonify({"error": str(ex)}), 400
        return jsonify({"ok": True})

    @app.post("/api/account/verify")
    def account_verify():
        return complete("register")

    @app.post("/api/account/reset/complete")
    def account_reset_complete():
        return complete("reset")

    @app.post("/api/account/login")
    def account_login():
        data = body()
        token, throttled = service.login(data.get("email"), data.get("password"), ip())
        if throttled:
            return jsonify({"error": "Слишком много попыток. Повторите через 15 минут или восстановите пароль."}), 429, {"Retry-After": str(WINDOW)}
        if not token:
            return jsonify({"error": "Неверная почта или пароль."}), 401
        return jsonify({"token": token, "token_type": "Bearer", "expires_in": SESSION_TTL})

    @app.post("/api/account/browser/login")
    def browser_login():
        if not trusted_origin(app.config["PUBLIC_BASE_URL"]) or not request.is_json:
            return jsonify({"error": "Недопустимый источник запроса."}), 403
        data = body()
        token, throttled = service.login(data.get("email"), data.get("password"), ip())
        if throttled:
            return jsonify({"error": "Слишком много попыток. Повторите через 15 минут."}), 429, {"Retry-After": str(WINDOW)}
        if not token:
            return jsonify({"error": "Неверная почта или пароль."}), 401
        previous = browser_token()
        if previous and service.session(previous):
            service.logout(previous)
        return set_browser_cookie(jsonify({"ok": True}), token, SESSION_TTL)

    @app.post("/api/account/desktop/login")
    def desktop_login():
        data = body()
        install_id = data.get("install_id")
        try:
            token, throttled = service.login(data.get("email"), data.get("password"), ip(),
                                             kind="desktop", install_id=install_id,
                                             transfer=data.get("transfer", False))
        except DesktopTransferRequired:
            return jsonify({"state": "transfer_required", "error": "Подтвердите перенос лицензии на этот компьютер."}), 409
        except AuthError as ex:
            return jsonify({"error": str(ex)}), 400
        if throttled:
            return jsonify({"error": "Слишком много попыток. Повторите через 15 минут."}), 429, {"Retry-After": str(WINDOW)}
        if not token:
            return jsonify({"error": "Неверная почта или пароль."}), 401
        result = service.desktop_lease(token, install_id)
        return jsonify({"token": token, "token_type": "Bearer", **result})

    @app.post("/api/account/desktop/lease")
    def desktop_lease():
        try:
            result = service.desktop_lease(auth(), body().get("install_id"))
        except AuthError:
            return jsonify({"error": "Сессия не авторизована."}), 403
        return jsonify(result), 403 if result["state"] == "replaced" else 200

    @app.post("/api/account/desktop/revoke")
    def desktop_revoke():
        try:
            service.desktop_revoke(auth(), body().get("install_id"))
        except AuthError:
            return jsonify({"error": "Сессия не авторизована."}), 403
        return jsonify({"ok": True})

    @app.post("/api/account/desktop/release")
    def desktop_release():
        try:
            service.desktop_release(auth(), body().get("install_id"))
        except AuthError:
            return jsonify({"error": "Сессия не авторизована."}), 403
        return jsonify({"ok": True})

    @app.get("/api/account/me")
    def account_me():
        account = service.session(authenticated_token())
        if not account:
            return jsonify({"error": "Требуется вход."}), 401
        result=service.profile(account)
        from .synthetic_tariff_cabinet import fixture_mode, available
        if fixture_mode(app):
            result["fixture_checkout_mode"]=True
            result["new_checkout_available"]=False
            result["synthetic_local_preview_available"]=(available(app,account)
                and "Authorization" not in request.headers
                and browser_token()==authenticated_token())
            result["synthetic_checkout_available"]=(result["synthetic_local_preview_available"]
                and result.get("trial_payment_allowed") is True
                and result.get("tariff_preview",{}).get("state")=="synthetic-preview")
        return jsonify(result)

    @app.post("/api/account/autorenew")
    def account_autorenew():
        raw = authenticated_token()
        owner = service.session(raw)
        if not owner:
            return jsonify({"error": "Требуется вход."}), 401
        data = body()
        enabled = data.get("enabled")
        if type(enabled) is not bool:
            return jsonify({"error": "Укажите согласие на автопродление."}), 400
        if enabled:
            if (set(data) != {"enabled", "amount", "period_days", "paid_until"}
                    or not isinstance(data["amount"], str) or type(data["period_days"]) is not int
                    or not isinstance(data["paid_until"], str)):
                return jsonify({"error": "Требуется подтверждение суммы, периода и даты списания."}), 400
        elif set(data) != {"enabled"}:
            return jsonify({"error": "Некорректный запрос отказа."}), 400
        def still_authorized():
            # Recheck the same web session under the storage write lock.
            # Logout/password reset from another worker must serialize with consent.
            fresh = service.session(raw)
            return bool(fresh and fresh["id"] == owner["id"] and
                        fresh["firm_id"] == owner["firm_id"])
        try:
            service.st.set_personal_auto_renew(owner["firm_id"], enabled,
                data.get("amount"), data.get("period_days"), data.get("paid_until"),
                now=datetime.fromtimestamp(service.now(), timezone.utc).replace(tzinfo=None),
                authorize=still_authorized)
        except PermissionError:
            return jsonify({"error": "Требуется вход."}), 401
        except ManualRenewalOnly:
            return jsonify({"error": "Продление возможно только вручную через СБП."}), 409
        except (ValueError, TypeError, ArithmeticError):
            return jsonify({"error": "Условия изменились или способ оплаты не сохранён. Обновите кабинет."}), 409
        return jsonify(service.profile(owner))

    @app.post("/api/account/logout")
    def account_logout():
        raw = authenticated_token()
        if not service.session(raw):
            return jsonify({"error": "Требуется вход."}), 401
        service.logout(raw)
        response = jsonify({"ok": True})
        if "Authorization" not in request.headers:
            clear_browser_cookie(response)
        return response
