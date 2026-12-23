"""Experimental, opt-in personal phone read-only transport (not wired to production UI).
Separate key and credentials; no legacy journals, commands, activation credential or GitHub.
"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import license as LIC, secretstore
from .pilot_integrations import active as pilot_active, notice as pilot_notice

SETTING = "personal_relay_bundle"
TOKEN = re.compile(r"ps1_[A-Za-z0-9_-]{43}")
DEVICE = re.compile(r"[A-Za-z0-9_-]{16,64}")
NODE = re.compile(r"[A-Za-z0-9_-]{3,40}")
MAX_BYTES = 4 * 1024 * 1024
REFRESH_SECONDS = 1800
_lock = threading.Lock()


class MobileError(RuntimeError):
    pass


def experiment_enabled():
    from . import build_config
    return bool(LIC.COMMERCIAL_BUILD and build_config.PERSONAL_MOBILE_EXPERIMENT)


def enabled(db):
    if pilot_active():
        return False
    if not experiment_enabled():
        return False
    row=db.conn.execute("SELECT value FROM settings WHERE key=?",(SETTING,)).fetchone()
    return bool(row and isinstance(row[0],str) and row[0].startswith(secretstore.PREFIX))


def status(db):
    """Only nonsecret local status. No assertion of current server permission."""
    if not enabled(db):
        return {"configured":False}
    try:
        session,install=_session(db)
        state=_load(db,session,install)
        return {"configured":True,"expires_at":state["expires"],"last_push":state.get("last_push",0)}
    except MobileError:
        return {"configured":True,"needs_repair":True}

def _server(db):
    value = LIC.server_url(db)
    try:
        p = urlsplit(value)
        if (p.scheme != "https" or not p.hostname or p.username or p.password or p.query or p.fragment
                or p.path not in ("", "/") or not re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[0-9]+)?/?", value)):
            raise ValueError()
        _ = p.port
        return value.rstrip("/")
    except (ValueError, TypeError):
        raise MobileError("Сервер личной синхронизации не настроен.") from None


def _session(db, require_paid=True):
    if not experiment_enabled() or not secretstore.available():
        raise MobileError("Требуется защищённый коммерческий клиент Windows.")
    token = LIC._secure_account_token(db)
    install = LIC.install_id(db)
    if not token or not DEVICE.fullmatch(install) or (require_paid and not LIC.background_allowed(db)):
        raise MobileError("Войдите в действующий личный кабинет.")
    _server(db)
    return token, install


def _tag(token):
    return hashlib.sha256(token.encode()).hexdigest()


def _verify(db, token, install, require_paid=True):
    actual, own = _session(db, require_paid)
    if not hmac.compare_digest(token, actual) or install != own:
        raise MobileError("Сеанс изменился.")


def _account(db, token, install, endpoint, body, require_paid=True):
    _verify(db, token, install, require_paid)
    try:
        status, result = LIC._account_post(db, endpoint, body, token=token)
    except Exception:
        raise MobileError("Не удалось связаться с сервером личной синхронизации.") from None
    _verify(db, token, install, require_paid)
    if status != 200 or not isinstance(result, dict):
        raise MobileError("Личная синхронизация недоступна или запрос отклонён.")
    return result


def _issue(db, token, install, node, device, scope):
    result = _account(db, token, install, "/api/account/desktop/sync-token",
                      {"install_id":install,"device_id":device,"node_id":node,"scope":scope,"consent":True})
    value = result.get("token")
    expiry = result.get("expires_at")
    if (not isinstance(value,str) or not TOKEN.fullmatch(value) or result.get("scope") != scope
            or result.get("device_id") != device or result.get("node_id") != node
            or type(expiry) is not int or not int(time.time()) < expiry <= int(time.time())+31*86400):
        raise MobileError("Сервер вернул недействительное разрешение.")
    return value, expiry


def _revoke(db, token, install, scope):
    result = _account(db, token, install, "/api/account/desktop/sync-token/revoke",
                      {"install_id":install,"scope":scope},require_paid=False)
    if result.get("ok") is not True:
        raise MobileError("Отзыв доступа не подтверждён.")


def _relay(db, session, install, publisher, method, path, body, idem):
    _verify(db, session, install)
    if not TOKEN.fullmatch(publisher) or (method,path) not in (("PUT","/api/sync/node"),("POST","/api/sync/snapshot")):
        raise MobileError("Недопустимый канал синхронизации.")
    try:
        with requests.Session() as s:
            s.trust_env = False
            r = s.request(method, _server(db)+path, json=body, timeout=(5,20), allow_redirects=False,
                          headers={"Authorization":"Bearer "+publisher,"X-CourtMon-Install-Id":install,
                                   "Idempotency-Key":idem,"Accept":"application/json"})
            if r.status_code not in (200,201):
                raise MobileError("Сервер отклонил синхронизацию.")
            result = r.json()
    except Exception:
        raise MobileError("Не удалось подтвердить синхронизацию.") from None
    _verify(db, session, install)
    if not isinstance(result,dict):
        raise MobileError("Некорректный ответ синхронизации.")
    return result


def _seal(key,node,record,obj):
    data=json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode()
    if len(data)>MAX_BYTES:
        raise MobileError("Снимок слишком большой; данные не отправлены.")
    nonce=secrets.token_bytes(12)
    return nonce+AESGCM(key).encrypt(nonce,data,f"courtmon-personal/3|{node}|{record}".encode("ascii"))


def decrypt_snapshot(key,node,upload_id,blob):
    """Reference receiver for synthetic interoperability tests; authenticate before JSON."""
    if len(blob)>MAX_BYTES+28 or len(blob)<28 or not NODE.fullmatch(node):
        raise MobileError("Некорректный снимок.")
    try:
        if str(uuid.UUID(upload_id))!=upload_id:
            raise ValueError()
        obj=json.loads(AESGCM(key).decrypt(blob[:12],blob[12:],f"courtmon-personal/3|{node}|{upload_id}".encode("ascii")))
        if (not isinstance(obj,dict) or obj.get("v")!=3 or obj.get("node")!=node or obj.get("upload_id")!=upload_id
                or not isinstance(obj.get("cases"),list) or type(obj.get("generated")) is not int):
            raise ValueError()
        return obj
    except Exception:
        raise MobileError("Снимок не прошёл проверку подлинности.") from None


def _snapshot(db,node,upload_id):
    # Scope is intentionally small: no documents, URLs with access tokens, names,
    # free-text notes, browser data, settings, licence, commands, or local paths.
    fields=("number","court_name","instance","next_hearing")
    return {"v":3,"node":node,"upload_id":upload_id,"generated":int(time.time()),
            "cases":[{f:str(row[f] or "")[:512] for f in fields} for row in db.cases()]}


def _push(db,session,install,publisher,node,key,obj=None):
    upload_id=str(uuid.uuid4())
    obj=dict(obj) if obj is not None else _snapshot(db,node,upload_id)
    obj["upload_id"]=upload_id
    blob=_seal(key,node,upload_id,obj)
    result=_relay(db,session,install,publisher,"POST","/api/sync/snapshot",
                  {"node_id":node,"blob_b64":base64.b64encode(blob).decode(),
                   "sha256":hashlib.sha256(blob).hexdigest()},upload_id)
    if result.get("upload_id")!=upload_id or type(result.get("server_seq")) is not int or result["server_seq"]<1:
        raise MobileError("Сервер не подтвердил снимок.")
    return result["server_seq"]


def _set_locked(db,value):
    LIC._store_setting_locked(db,SETTING,value)


def _save(db,session,install,data,require_paid=True):
    if data:
        raw=json.dumps(data,separators=(",",":"))
        protected=secretstore.protect(raw)
        if not isinstance(protected,str) or not protected.startswith(secretstore.PREFIX) or secretstore.unprotect(protected)!=raw:
            raise MobileError("Не удалось защитить ключ телефона.")
    else:
        protected=""
    db.conn.execute("BEGIN IMMEDIATE")
    try:
        _verify(db,session,install,require_paid)
        _set_locked(db,protected)
        db.conn.commit()
    except BaseException:
        db.conn.rollback()
        raise


def _load(db,session,install):
    _verify(db,session,install)
    row=db.conn.execute("SELECT value FROM settings WHERE key=?",(SETTING,)).fetchone()
    if not row or not isinstance(row[0],str) or not row[0].startswith(secretstore.PREFIX):
        raise MobileError("Телефон не подключён.")
    try:
        b=json.loads(secretstore.unprotect(row[0]))
        if (b["session"]!=_tag(session) or b["install"]!=install or b["server"]!=_server(db)
                or not TOKEN.fullmatch(b["publisher"]) or not NODE.fullmatch(b["node"])
                or type(b["expires"]) is not int or b["expires"]<=int(time.time())
                or len(base64.b64decode(b["key"],validate=True))!=32):
            raise ValueError()
        return b
    except Exception:
        raise MobileError("Разрешение телефона истекло или изменился сеанс.") from None


@dataclass(frozen=True)
class Pairing:
    code: str = field(repr=False)
    expires_at: int


def pair(db, *, consent=False):
    """Explicit local opt-in. Returned QR secret is not persisted or logged.
    No UI exposure until the phone's separate read-only protocol is validated.
    """
    if pilot_active():
        raise MobileError(pilot_notice("Подключение телефона"))
    if consent is not True:
        raise MobileError("Нужно явное согласие на передачу зашифрованного расписания.")
    with _lock:
        session,install=_session(db)
        with LIC.paid_operation(db):
            _save(db,session,install,None)
            # Old phone loses its server access before a new encryption key is used.
            _revoke(db,session,install,"mobile_read")
            node="p-"+hashlib.sha256(install.encode()).hexdigest()[:32]
            publisher,expires=_issue(db,session,install,node,install,"desktop_publish")
            key=secrets.token_bytes(32)
            heartbeat=base64.b64encode(_seal(key,node,"heartbeat",{"v":3})).decode()
            result=_relay(db,session,install,publisher,"PUT","/api/sync/node",
                          {"node_id":node,"heartbeat":heartbeat},str(uuid.uuid4()))
            if result.get("node_id")!=node:
                raise MobileError("Сервер не подтвердил узел.")
            initial=_snapshot(db,node,"")
            seq=_push(db,session,install,publisher,node,key,initial)
            phone=uuid.uuid4().hex
            reader,reader_expiry=_issue(db,session,install,node,phone,"mobile_read")
            try:
                _save(db,session,install,{"session":_tag(session),"install":install,"server":_server(db),
                       "node":node,"publisher":publisher,"expires":min(expires,reader_expiry),
                       "key":base64.b64encode(key).decode(),"last_push":initial["generated"],
                       "last_seq":seq,"last_fingerprint":_fingerprint(initial)})
            except Exception:
                try:
                    _revoke(db,session,install,"mobile_read")
                except MobileError:
                    pass
                raise
            return Pairing("courtmon://pair-personal?"+urlencode({"v":"3","r":_server(db),"n":node,"d":phone,
                           "t":reader,"k":base64.urlsafe_b64encode(key).decode().rstrip("=")}),reader_expiry)


def _fingerprint(snapshot):
    # Exclude changing upload id/time. No case content or plaintext hash is stored
    # outside the user-specific encrypted bundle.
    raw=json.dumps(snapshot["cases"],ensure_ascii=False,separators=(",",":"),sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()


def publish(db, *, force=True):
    if pilot_active():
        raise MobileError(pilot_notice("Снимок телефона"))
    with _lock:
        session,install=_session(db)
        with LIC.paid_operation(db):
            b=_load(db,session,install)
            obj=_snapshot(db,b["node"],"")
            fingerprint=_fingerprint(obj)
            last=b.get("last_push",0)
            seq=b.get("last_seq",0)
            if type(last) is int and last>obj["generated"]:
                raise MobileError("Время компьютера изменилось; снимок не отправлен.")
            if (not force and type(last) is int and last>0 and 0<=obj["generated"]-last<REFRESH_SECONDS
                    and type(seq) is int and seq>0 and b.get("last_fingerprint")==fingerprint):
                return seq
            seq=_push(db,session,install,b["publisher"],b["node"],base64.b64decode(b["key"],validate=True),obj)
            b.update(last_push=obj["generated"],last_seq=seq,last_fingerprint=fingerprint)
            _save(db,session,install,b)
            return seq


def disconnect(db):
    """Stop local publishing even if the server is unreachable; report unconfirmed revoke."""
    if pilot_active():
        raise MobileError(pilot_notice("Отзыв доступа телефона"))
    with _lock:
        session,install=_session(db,require_paid=False)
        _save(db,session,install,None,require_paid=False)
        # Revocation is not a paid operation. Even expired subscriptions can
        # explicitly remove server credentials if their account session persists.
        _revoke(db,session,install,"mobile_read")
        _revoke(db,session,install,"desktop_publish")
