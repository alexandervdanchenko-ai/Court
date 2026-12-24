"""Session-local, read-only personal LAN companion. No relay or legacy journal.

Only explicit private-IPv4 HTTPS, per-device scope and AES key, one-use invites
and a fresh TLS key per PC session. No persisted secrets or cloud data.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import ssl
import threading
import time
import uuid
from datetime import date
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode

from . import personal_mobile as P

INVITE_SECONDS = 120
MAX_DEVICES = 8
MAX_ACTIVE_REQUESTS = 4
PRIVATE = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8","172.16.0.0/12","192.168.0.0/16"))
DEVICE = re.compile(r"[a-z0-9]{32}\Z")
TOKEN = re.compile(r"(?:pq1_|pl1_)[A-Za-z0-9_-]{43}\Z")


class LanError(RuntimeError):
    pass


class PublicDetailError(LanError):
    """Projection failure, not a revoked authenticated grant."""
    pass


_PUBLIC_DETAIL_KEYS = {"hearing_type", "hearing_date", "hearing_time", "room",
                       "plaintiffs", "defendants", "participants_complete"}
_PUBLIC_DETAIL_OPTIONAL = {"plaintiff_total", "defendant_total"}
_PUBLIC_HEARING_TYPES = {"hearing", "preliminary", "conversation", "interview", "preparation", "unknown"}


def _public_text(value, *, nonempty=False):
    return (type(value) is str and len(value) <= 512 and value == value.strip()
            and (not nonempty or bool(value)) and not any(ord(c) < 32 or ord(c) == 127
                or 0x202a <= ord(c) <= 0x202e or 0x2066 <= ord(c) <= 0x2069 for c in value))


def _validated_public_details(raw):
    """Validate only the exact public projection; source provenance belongs to
    the scoped read-only provider. Never infer a name, date or hearing kind.
    No party/case count cap: _seal applies its overall byte budget.
    """
    if (type(raw) is not dict or not _PUBLIC_DETAIL_KEYS <= raw.keys()
            or not raw.keys() <= _PUBLIC_DETAIL_KEYS | _PUBLIC_DETAIL_OPTIONAL):
        raise PublicDetailError("Некорректные публичные реквизиты.")
    kind=raw["hearing_type"];day=raw["hearing_date"];clock=raw["hearing_time"]
    if type(kind) is not str or kind not in _PUBLIC_HEARING_TYPES:
        raise PublicDetailError("Некорректный вид заседания.")
    if day is not None:
        if type(day) is not str or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",day):
            raise PublicDetailError("Некорректная дата заседания.")
        try:
            value=date.fromisoformat(day)
            if not 1900<=value.year<=9998:raise ValueError()
        except ValueError:raise PublicDetailError("Некорректная дата заседания.") from None
    if clock is not None and (day is None or type(clock) is not str or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",clock)):
        raise PublicDetailError("Некорректное время заседания.")
    if not _public_text(raw["room"]) or type(raw["participants_complete"]) is not bool:
        raise PublicDetailError("Некорректные публичные реквизиты.")
    result={k:raw[k] for k in _PUBLIC_DETAIL_KEYS}
    for role,total in (("plaintiffs","plaintiff_total"),("defendants","defendant_total")):
        names=raw[role]
        if type(names) is not list or not all(_public_text(name,nonempty=True) for name in names):
            raise PublicDetailError("Некорректные имена публичных сторон.")
        result[role]=list(names)
        if total in raw:
            count=raw[total]
            if (type(count) is not int or not len(names)<=count<=2_147_483_647
                    or (raw["participants_complete"] and count!=len(names))):
                raise PublicDetailError("Некорректное число публичных сторон.")
            result[total]=count
    return result


def private_ipv4(host):
    try:
        addr=ipaddress.IPv4Address(host)
        return str(addr)==host and any(addr in subnet for subnet in PRIVATE)
    except (ValueError,TypeError):
        return False


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _token(prefix):
    return prefix+_b64(secrets.token_bytes(32))


def _digest(token):
    return hashlib.sha256(token.encode("ascii")).digest()


def _json(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode("utf-8")


@dataclass(frozen=True)
class Pairing:
    code:str=field(repr=False)
    expires_at:int=0


@dataclass
class _Device:
    key:bytes=field(repr=False)
    invite_hash:bytes=field(repr=False)
    invite_expiry:int
    token_hash:bytes|None=field(default=None,repr=False)
    sequence:int=0
    allow_details:bool=False


class PersonalLanServer:
    def __init__(self,db_path,guard,*,host,port=0,now=time.time,snapshot_provider=None,allow_public_details=False):
        if not private_ipv4(host) or type(port) is not int or not 0<=port<=65535:
            raise LanError("Выберите локальный IPv4-адрес этого ПК (10.x, 172.16–31.x или 192.168.x).")
        self.db_path=db_path
        self.guard=guard
        self.host=host
        self.port=port
        self.now=now
        self.snapshot_provider=snapshot_provider or self._snapshot
        if type(allow_public_details) is not bool:raise LanError("Некорректное разрешение публичных реквизитов.")
        self._allow_public_details=allow_public_details
        self._lock=threading.RLock()
        self._stop=threading.Event()
        self._http=None
        self._thread=None
        self._binding=None
        self._devices={}
        self._node=""
        self._pin=""
        self._origin=""

    def _checked(self,claim):
        try:
            binding,paid,until=claim
            now=int(self.now())
            if (not isinstance(binding,str) or not binding or not binding.isascii() or
                    type(paid) is not int or type(until) is not int or
                    not now<until<=paid or paid>4_102_444_800 or
                    (self._binding is not None and not hmac.compare_digest(binding,self._binding))):
                raise ValueError()
            return binding,paid,min(until,now+60)
        except (ValueError,TypeError):
            raise LanError("Доступ личного аккаунта не подтверждён.") from None

    def start(self):
        # TLS private key is temporary and independent of legacy Wi-Fi.
        from .wifi import CertificateStore
        with self._lock:
            if self._http is not None:
                raise LanError("Локальная синхронизация уже запущена.")
            with self.guard() as claim:
                self._binding,_,_=self._checked(claim)
            try:
                identity=CertificateStore._create()
                server=_Server((self.host,self.port),_Handler,self,identity.ssl_context())
                self._pin=identity.spki_sha256
                self._node="p-"+secrets.token_hex(16)
                self._origin=f"https://{self.host}:{server.server_port}"
                self._stop.clear()
                self._http=server
                self._thread=threading.Thread(target=server.serve_forever,
                    kwargs={"poll_interval":0.2},daemon=True,name="CourtMonitor-personal-lan")
                self._thread.start()
            except Exception:
                self._binding=None
                self._stop.set()
                if self._http is not None:self._http.server_close()
                self._http=None;self._thread=None
                raise LanError("Не удалось открыть выбранный локальный адрес.") from None
        return self.status()

    def _purge(self):
        now=int(self.now())
        for device,item in list(self._devices.items()):
            if item.token_hash is None and item.invite_expiry<=now:
                del self._devices[device]

    def issue_qr(self):
        with self._lock:
            if self._stop.is_set() or self._http is None:
                raise LanError("Сначала запустите локальное подключение.")
            with self.guard() as claim:
                self._checked(claim)
                self._purge()
                if len(self._devices)>=MAX_DEVICES:
                    raise LanError("Отзовите неиспользуемое подключение телефона.")
                device=uuid.uuid4().hex;invite=_token("pq1_")
                key=secrets.token_bytes(32);expires=int(self.now())+INVITE_SECONDS
                self._devices[device]=_Device(key,_digest(invite),expires,allow_details=self._allow_public_details)
                return Pairing("courtmon://pair-personal?"+urlencode(
                    {"v":4,"r":self._origin,"n":self._node,"d":device,
                     "t":invite,"k":_b64(key),"fp":self._pin}),expires)

    def status(self):
        with self._lock:
            self._purge()
            devices=sum(d.token_hash is not None for d in self._devices.values())
            running=self._http is not None and not self._stop.is_set()
            return {"configured":running,"running":running,"devices":devices,
                    "invites":len(self._devices)-devices}

    def revoke(self,device=None):
        with self._lock:
            if device is None:
                count=len(self._devices);self._devices.clear();return count
            return int(self._devices.pop(device,None) is not None)

    def stop(self):
        # Invalidate first; no subsequent request sees a usable token.
        self._stop.set()
        server=self._http
        if server is not None:server.close_clients()
        with self._lock:
            self._devices.clear()
            self._binding=None;self._node="";self._pin="";self._origin=""
            self._http=None;thread=self._thread;self._thread=None
        if server is not None:
            server.shutdown();server.server_close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2)

    def _snapshot(self,node,upload):
        # A standalone bridge must never instantiate Database() against the
        # user's existing installation: that constructor can migrate its schema.
        import sqlite3
        from pathlib import Path
        uri=Path(self.db_path).resolve(strict=True).as_uri()+"?mode=ro"
        conn=sqlite3.connect(uri,uri=True,timeout=3)
        try:
            conn.execute("PRAGMA query_only=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            conn.row_factory=sqlite3.Row
            rows=conn.execute("""SELECT cases.number, courts.name AS court_name,
                cases.instance, cases.next_hearing FROM cases
                LEFT JOIN courts ON courts.id=cases.court_id
                ORDER BY COALESCE(cases.next_hearing,'9999'),cases.id""")
            return {"cases":[dict(row) for row in rows]}
        finally:
            conn.close()

    def _dispatch(self,method,path,device,authorization,send,schema=3):
        """Transport boundary. send(status,bytes) executes while guard is held."""
        # No private/account data is touched before a scoped token match.
        if (not DEVICE.fullmatch(device or "") or not isinstance(authorization,str)
                or not authorization.startswith("Bearer ") or
                not TOKEN.fullmatch(authorization[7:])):
            send(401,b'{}');return
        token=authorization[7:]
        with self._lock:
            self._purge()
            item=self._devices.get(device)
            if self._stop.is_set() or item is None:
                send(403,b'{}');return
            if type(schema) is not int or schema not in (3,4,5):
                send(400,b'{}');return
            pairing=method=="POST" and path=="/api/personal/pair"
            reading=method=="GET" and path==f"/api/personal/snapshot?node_id={self._node}&after=0"
            if not pairing and not reading:
                send(404,b'{}');return
            expected=item.invite_hash if pairing and item.token_hash is None else item.token_hash if reading else None
            if (expected is None or not token.startswith("pq1_" if pairing else "pl1_")
                    or not hmac.compare_digest(_digest(token),expected)):
                send(403,b'{}');return
            try:
                with self.guard() as claim:
                    _,paid,until=self._checked(claim)
                    now=int(self.now())
                    if self._stop.is_set():raise LanError("Остановлено.")
                    if pairing:
                        if item.invite_expiry<=now:raise LanError("Код истёк.")
                        new=_token("pl1_")
                        item.token_hash=_digest(new)
                        item.invite_hash=b""
                        send(200,_json({"token":new}))
                        return
                    upload=str(uuid.uuid4())
                    projection_error=None
                    try:
                        raw=self.snapshot_provider(self._node,upload)
                        if type(raw) is not dict or type(raw.get("cases")) is not list:
                            raise ValueError("Invalid snapshot provider payload.")
                        # Only a trusted paired client requesting 5 AND the explicit
                        # PC grant can receive public details. Older clients and an
                        # ungranted request get precisely the previous projection.
                        effective=4 if schema==5 and not (item.allow_details and self._allow_public_details) else schema
                        fields=("number","court_name","instance","next_hearing")
                        cases=[];refs={}
                        if effective in (4,5):
                            from .stable_lan_snapshot import validate_public_case_url,validate_public_uid
                        for row in raw["cases"]:
                            case={f:str(row[f] or "")[:512] for f in fields}
                            if effective in (4,5):
                                ref=row.get("case_ref")
                                url=validate_public_case_url(row.get("public_url"))
                                uid=validate_public_uid(row.get("uid"))
                                if isinstance(ref,str) and re.fullmatch(r"[a-f0-9]{64}",ref) and url:
                                    if ref in refs:
                                        old=refs[ref]
                                        if old is not None:
                                            for k in ("case_ref","public_url","uid","details"):old.pop(k,None)
                                        refs[ref]=None
                                    else:
                                        refs[ref]=case
                                        case.update(case_ref=ref,public_url=url)
                                        if uid:case["uid"]=uid
                                        if effective==5 and "details" in row:
                                            case["details"]=_validated_public_details(row["details"])
                            cases.append(case)
                        # The provider may cross a wall-clock second while reading.
                        # Never fabricate freshness, but validate against the current time.
                        now=int(self.now())
                        generated=raw.get("generated",now)
                        if type(generated) is not int or not 0<generated<=now:
                            raise LanError("Некорректное время снимка.")
                        obj={"v":effective,"node":self._node,"upload_id":upload,"generated":generated,"cases":cases}
                        try:blob=P._seal(item.key,self._node,upload,obj)
                        except P.MobileError:
                            if effective==5:raise PublicDetailError("Публичный снимок слишком большой.") from None
                            raise
                    except PublicDetailError:
                        projection_error=422
                    except Exception:
                        # Source/projection failures are temporary, not token revocation.
                        # No payload has been sent yet; do not disclose the source error.
                        projection_error=503
                    # The guard is held; recheck the local lease and stop signal before sending.
                    if self._stop.is_set() or int(self.now())>=until:raise LanError("Разрешение истекло.")
                    if projection_error is not None:
                        send(projection_error,b'{}');return
                    item.sequence+=1
                    env={"access":{"checked_at":now,"subscription_until":paid,"access_until":until},
                         "items":[{"node_id":self._node,"server_seq":item.sequence,"upload_id":upload,
                                   "sha256":hashlib.sha256(blob).hexdigest(),
                                   "received_at":str(now),"blob_b64":base64.b64encode(blob).decode("ascii")}]}
                    send(200,_json(env))
            except OSError:
                # The connection may already have received headers or been
                # cancelled by stop(); do not attempt a second HTTP response.
                return
            except (LanError,P.MobileError,ValueError,KeyError,TypeError):
                send(403,b'{}')
            except Exception:
                # Do not log request, secrets, bound account or case fields.
                send(503,b'{}')


class _Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=8
    allow_reuse_address=False

    def __init__(self,address,handler,owner,context):
        self.owner=owner;self.context=context
        self.slots=threading.BoundedSemaphore(MAX_ACTIVE_REQUESTS)
        self.clients=set();self.client_lock=threading.Lock()
        super().__init__(address,handler)

    def process_request(self,request,address):
        if not private_ipv4(address[0]) or not self.slots.acquire(blocking=False):
            self.shutdown_request(request);return
        with self.client_lock:self.clients.add(request)
        try:super().process_request(request,address)
        except BaseException:
            with self.client_lock:self.clients.discard(request)
            self.slots.release();raise

    def process_request_thread(self,request,address):
        wrapped=None
        try:
            request.settimeout(4)
            # Handshake occurs in a bounded worker, not in the accepting thread.
            wrapped=self.context.wrap_socket(request,server_side=True,do_handshake_on_connect=False)
            with self.client_lock:
                self.clients.discard(request);self.clients.add(wrapped)
            wrapped.settimeout(4);wrapped.do_handshake()
            self.finish_request(wrapped,address)
        except (OSError,ssl.SSLError):
            pass
        except Exception:
            pass
        finally:
            with self.client_lock:
                self.clients.discard(request);self.clients.discard(wrapped)
            self.shutdown_request(wrapped or request)
            self.slots.release()

    def close_clients(self):
        with self.client_lock:
            for sock in tuple(self.clients):
                try:sock.shutdown(2)
                except OSError:pass
                try:sock.close()
                except OSError:pass


class _Handler(BaseHTTPRequestHandler):
    protocol_version="HTTP/1.0"
    server_version="CourtMonitor"
    sys_version=""

    def log_message(self,*_args):
        pass

    def _route(self):
        def send(status,body):
            self.close_connection=True
            self.send_response(status)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("Connection","close")
            self.end_headers();self.wfile.write(body)
        def single(name):
            values=self.headers.get_all(name,[])
            return values[0] if len(values)==1 else ""
        if self.headers.get("Transfer-Encoding") is not None or self.headers.get_all("Content-Length",[]) not in ([],["0"]):
            send(400,b'{}');return
        schemas=self.headers.get_all("X-CourtMon-Snapshot-Schema",[])
        if schemas not in ([],["3"],["4"],["5"]):
            send(400,b'{}');return
        self.server.owner._dispatch(self.command,self.path,single("X-CourtMon-Install-Id"),
                                    single("Authorization"),send,schema=int(schemas[0]) if schemas else 3)

    do_GET=_route
    do_POST=_route
