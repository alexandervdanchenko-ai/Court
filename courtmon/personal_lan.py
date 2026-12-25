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
import weakref
from contextlib import contextmanager
from datetime import date
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlencode

from . import personal_lan_crypto as P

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
        # Independent lock: claiming admission never waits for a snapshot or TLS worker.
        self._exit_lock=threading.RLock()
        self._exit_active=set()
        self._exit_unknown=False
        self._exit_owner=self._exit_token=self._exit_outer=None
        self._exit_stage="open"
        self._exit_seen=weakref.WeakSet()
        self._exit_owner_thread=None
        self._exit_terminal=None
        self._exit_terminal_refs=None
        self._http=None
        self._thread=None
        self._serve_entered=self._serve_finished=None
        self._legacy_stop_lock=threading.Lock()
        self._binding=None
        self._devices={}
        self._node=""
        self._pin=""
        self._origin=""

    def _exit_match(self,owner,token,outer):
        return (type(owner) is object and owner is self._exit_owner
                and token is not None and token is self._exit_token
                and outer is self._exit_outer)

    def claim_exit_admission(self,owner,outer):
        """Reversible local admission only, not listener termination."""
        with self._exit_lock:
            if type(owner) is not object or type(outer) is not threading.Event or outer.is_set():
                return None
            if self._exit_token is not None:
                return self._exit_token if owner is self._exit_owner and outer is self._exit_outer else None
            if outer in self._exit_seen:
                return None
            self._exit_seen.add(outer)
            self._exit_owner,self._exit_token,self._exit_outer=owner,object(),outer
            self._exit_owner_thread=threading.get_ident()
            self._exit_stage="paused"
            return self._exit_token

    def _admit_exit_operation(self,*,security=False):
        with self._exit_lock:
            if self._exit_token is not None:
                if not security:
                    return None
                # Revocation/expiry/stop remain possible, but any intervening
                # security operation invalidates prior staged readiness.
                if self._exit_outer.is_set():
                    self._exit_unknown=True
                if self._exit_terminal is None:
                    self._exit_stage="paused"
            ticket=object()
            self._exit_active.add(ticket)
            return ticket

    def _finish_exit_operation(self,ticket):
        with self._exit_lock:
            if ticket not in self._exit_active:
                self._exit_unknown=True
                return
            self._exit_active.remove(ticket)

    def _unknown_exit_operation(self):
        with self._exit_lock:
            self._exit_unknown=True

    @contextmanager
    def _exit_operation(self,*,security=False):
        ticket=self._admit_exit_operation(security=security)
        if ticket is None:
            raise LanError("Локальная синхронизация ожидает завершения работы.")
        try:
            yield
        finally:
            self._finish_exit_operation(ticket)

    def exit_local_quiescent(self,owner,token,outer):
        """Tracked operations complete; listener/thread ownership is NOT sealed."""
        with self._exit_lock:
            if not self._exit_match(owner,token,outer):
                return False
            if outer.is_set():
                self._exit_unknown=True
            return (not self._exit_unknown and not self._exit_active and not outer.is_set()
                    and self._exit_stage=="paused")

    def prepare_exit_resume(self,owner,token,outer):
        with self._exit_lock:
            if not self._exit_match(owner,token,outer):
                return False
            if outer.is_set():
                self._exit_unknown=True
            if self._exit_unknown or self._exit_active or outer.is_set():
                return False
            if self._exit_stage not in ("paused","prepared","staged","ready"):
                return False
            self._exit_stage="prepared"
            return True

    def stage_exit_resume(self,owner,token,outer):
        with self._exit_lock:
            if not self._exit_match(owner,token,outer):
                return False
            if outer.is_set():
                self._exit_unknown=True
            if self._exit_unknown or self._exit_active or outer.is_set() or self._exit_stage!="prepared":
                return False
            self._exit_stage="staged"
            return True

    def staged_exit_resume_ready(self,owner,token,outer):
        with self._exit_lock:
            if not self._exit_match(owner,token,outer):
                return False
            if outer.is_set():
                self._exit_unknown=True
            if self._exit_unknown or self._exit_active or outer.is_set() or self._exit_stage not in ("staged","ready"):
                return False
            self._exit_stage="ready"
            return True

    def release_exit_resume(self,owner,token,outer):
        """Only the external owner may set the master Event, after all ready."""
        with self._exit_lock:
            if not self._exit_match(owner,token,outer):
                return False
            if self._exit_unknown or self._exit_active or not outer.is_set() or self._exit_stage!="ready":
                if outer.is_set():
                    self._exit_unknown=True
                return False
            self._exit_owner=self._exit_token=self._exit_outer=None
            self._exit_owner_thread=None
            self._exit_stage="open"
            return True

    def _terminal_match(self,owner,token,outer,terminal):
        return (self._exit_match(owner,token,outer) and terminal is not None
                and terminal is self._exit_terminal)

    def _invalidate_access(self,*,blocking=True):
        # Revocation is immediate even while an admitted handler holds the
        # snapshot lock. A frozen UI stop must not wait on that handler.
        self._stop.set()
        if not self._lock.acquire(blocking=blocking):
            return False
        try:
            self._devices.clear()
            self._binding=None;self._node="";self._pin="";self._origin=""
            return True
        finally:
            self._lock.release()

    def begin_exit_terminal(self,owner,token,outer):
        """Irreversible local seal after reversible drain, on claiming thread.

        This does not wait, close sockets, or assert global exit readiness.
        Existing exact refs stay attached until a separate worker proves close.
        """
        with self._exit_lock:
            if (not self._exit_match(owner,token,outer)
                    or threading.get_ident()!=self._exit_owner_thread
                    or self._exit_terminal is not None):
                return None
            if not self.exit_local_quiescent(owner,token,outer):
                return None
            terminal=object()
            self._exit_terminal=terminal
            self._exit_stage="terminal_preparing"
        try:
            self._invalidate_access()
            # Admission remains sealed; only permitted security revocations may occur.
            with self._lock:
                refs=(self._http,self._thread,self._serve_entered,self._serve_finished)
        except BaseException:
            self._terminal_failure()
            return terminal
        with self._exit_lock:
            self._exit_terminal_refs=refs
            if self._exit_unknown or outer.is_set():
                self._exit_unknown=True
                self._exit_stage="terminal_unknown"
            else:self._exit_stage="terminal_claimed"
            return terminal

    def observe_exit_terminal_timeout(self,owner,token,outer,terminal):
        """An owner observed no timely proof; preserve refs, forbid retry/late success."""
        with self._exit_lock:
            if (not self._terminal_match(owner,token,outer,terminal)
                    or threading.get_ident()!=self._exit_owner_thread
                    or self._exit_stage not in ("terminal_claimed","terminal_running")):
                return False
            self._exit_unknown=True
            self._exit_stage="terminal_unknown"
            return True

    def _terminal_failure(self):
        with self._exit_lock:
            self._exit_unknown=True
            self._exit_stage="terminal_unknown"
        return False

    def complete_exit_terminal(self,owner,token,outer,terminal):
        """One caller-owned worker; no actual GUI shutdown or force close.

        A blocking listener shutdown may outlive the caller's deadline. The
        owner can record timeout without waiting; late results cannot clear refs.
        """
        with self._exit_lock:
            if (not self._terminal_match(owner,token,outer,terminal)
                    or threading.get_ident()==self._exit_owner_thread
                    or self._exit_stage!="terminal_claimed"):
                return False
            if self._exit_unknown or outer.is_set():
                return self._terminal_failure()
            if self._exit_active:
                return False  # no worker has started; only security actions can be active
            self._exit_stage="terminal_running"
            refs=self._exit_terminal_refs
        try:
            server,thread,entered,finished=refs
            if server is None:
                if any(x is not None for x in refs):
                    return self._terminal_failure()
            else:
                if (type(thread) is not threading.Thread or thread is threading.current_thread()
                        or type(entered) is not threading.Event or type(finished) is not threading.Event
                        or not entered.is_set()):
                    return self._terminal_failure()
                # No new accepted request can reach TLS while sealed. Already
                # tracked requests were drained before the seal; never abort them.
                with server.client_lock:
                    if server.clients or server.request_tickets:
                        return self._terminal_failure()
                if thread.is_alive() is True:
                    server.shutdown()
                elif thread.is_alive() is not False:
                    return self._terminal_failure()
                thread.join(timeout=2)
                if thread.is_alive() is not False or not finished.is_set():
                    return self._terminal_failure()
                with self._exit_lock:
                    if self._exit_unknown or outer.is_set() or self._exit_stage!="terminal_running":
                        return self._terminal_failure()
                server.server_close()
                if server.socket.fileno()!=-1:
                    return self._terminal_failure()
                with server.client_lock:
                    if server.clients or server.request_tickets:
                        return self._terminal_failure()
            # Do not publish readiness or lose ownership after timeout, unknown
            # cleanup, changed refs, or external generation change.
            with self._lock:
                with self._exit_lock:
                    current=(self._http,self._thread,self._serve_entered,self._serve_finished)
                    if (not self._terminal_match(owner,token,outer,terminal)
                            or self._exit_stage!="terminal_running" or self._exit_unknown
                            or outer.is_set() or self._exit_active
                            or not all(a is b for a,b in zip(current,refs))):
                        return self._terminal_failure()
                    self._http=self._thread=self._serve_entered=self._serve_finished=None
                    self._exit_terminal_refs=None
                    self._exit_stage="terminal_complete"
                    return True
        except BaseException:
            return self._terminal_failure()

    def exit_terminal_ready(self,owner,token,outer,terminal):
        """Positive local listener/worker close proof only; not global readiness."""
        with self._exit_lock:
            if not self._terminal_match(owner,token,outer,terminal):
                return False
            if outer.is_set():
                self._exit_unknown=True
            return (self._exit_stage=="terminal_complete" and not self._exit_unknown
                    and not self._exit_active and not outer.is_set()
                    and self._exit_terminal_refs is None)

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
        with self._exit_operation():
            return self._start()

    def _start(self):
        # TLS private key is temporary and independent of legacy Wi-Fi.
        with self._lock:
            if self._http is not None:
                raise LanError("Локальная синхронизация уже запущена.")
            with self.guard() as claim:
                self._binding,_,_=self._checked(claim)
            try:
                identity=P.create_identity()
                server=_Server((self.host,self.port),_Handler,self,identity.ssl_context())
                self._pin=identity.spki_sha256
                self._node="p-"+secrets.token_hex(16)
                self._origin=f"https://{self.host}:{server.server_port}"
                self._stop.clear()
                self._http=server
                self._serve_entered=threading.Event()
                self._serve_finished=threading.Event()
                self._thread=threading.Thread(target=self._serve_owned,
                    args=(server,self._serve_entered,self._serve_finished),daemon=True,name="CourtMonitor-personal-lan")
                try:
                    self._thread.start()
                except BaseException:
                    self._unknown_exit_operation()
                    raise
            except Exception:
                self._binding=None
                self._stop.set()
                # On uncertain worker startup, preserve ownership; do not
                # close the listener from an uncertain owner or allow a second.
                with self._exit_lock:
                    known=not self._exit_unknown
                if known:
                    if self._http is not None:
                        try:self._http.server_close()
                        except BaseException:
                            self._unknown_exit_operation()
                            raise
                    self._http=self._thread=self._serve_entered=self._serve_finished=None
                raise LanError("Не удалось открыть выбранный локальный адрес.") from None
        return self.status()

    def _serve_owned(self,server,entered,finished):
        entered.set()
        try:
            server.serve_forever(poll_interval=0.2)
        except BaseException:
            self._unknown_exit_operation()
            raise
        finally:
            finished.set()

    def _purge(self):
        now=int(self.now())
        for device,item in list(self._devices.items()):
            if item.token_hash is None and item.invite_expiry<=now:
                del self._devices[device]

    def issue_qr(self):
        with self._exit_operation():
            return self._issue_qr()

    def _issue_qr(self):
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
        with self._exit_operation(security=True):
            return self._revoke(device)

    def _revoke(self,device=None):
        with self._lock:
            if device is None:
                count=len(self._devices);self._devices.clear();return count
            return int(self._devices.pop(device,None) is not None)

    def stop(self):
        with self._exit_operation(security=True):
            with self._exit_lock:
                frozen=self._exit_token is not None or self._exit_unknown
            if frozen:
                # UI existing failure path retains this server; credentials
                # become invalid immediately but no second cleanup is started.
                self._invalidate_access(blocking=False)
                raise LanError("Доступ отозван, завершение локального сервера ещё не подтверждено.")
            if not self._legacy_stop_lock.acquire(blocking=False):
                self._invalidate_access(blocking=False)
                raise LanError("Завершение локального сервера уже выполняется.")
            try:
                return self._legacy_stop()
            except BaseException:
                self._unknown_exit_operation()
                raise
            finally:
                self._legacy_stop_lock.release()

    def _legacy_stop(self):
        # Normal explicit stop still revokes and closes clients immediately.
        # Keep actual listener/thread refs until their close is confirmed.
        self._stop.set()
        server=self._http
        # Preserve the old ordering: close admitted clients before waiting for
        # the snapshot lock. This is the explicit legacy stop, not the seal.
        if server is not None:
            server.close_clients()
        self._invalidate_access()
        with self._lock:
            if self._http is not server:
                raise LanError("Владелец локального сервера изменился.")
            thread=self._thread
        if thread is threading.current_thread():
            raise LanError("Остановка собственного потока не подтверждена.")
        if server is not None:
            if thread is not None and thread.is_alive():
                server.shutdown()
            server.server_close()
            sock=getattr(server,"socket",None)
            if sock is not None and sock.fileno()!=-1:
                raise LanError("Закрытие локального сокета не подтверждено.")
        if thread is not None:
            thread.join(timeout=2)
            if thread.is_alive():
                raise LanError("Поток локального сервера ещё не завершён.")
        with self._lock:
            if self._http is not server or self._thread is not thread:
                raise LanError("Владелец локального сервера изменился.")
            self._http=self._thread=self._serve_entered=self._serve_finished=None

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
        """Refuse newly entered routing while paused, even if TLS was admitted."""
        ticket=self._admit_exit_operation()
        if ticket is None:
            send(503,b'{}')
            return
        try:
            return self._dispatch_admitted(method,path,device,authorization,send,schema)
        finally:
            self._finish_exit_operation(ticket)

    def _dispatch_admitted(self,method,path,device,authorization,send,schema=3):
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
        self.request_tickets={}
        super().__init__(address,handler)

    def process_request(self,request,address):
        ticket=self.owner._admit_exit_operation()
        if ticket is None:
            # No TLS, guard, database or response is started for late work.
            try:self.shutdown_request(request)
            except BaseException:
                self.owner._unknown_exit_operation()
                raise
            return
        if not private_ipv4(address[0]) or not self.slots.acquire(blocking=False):
            try:self.shutdown_request(request)
            except BaseException:
                self.owner._unknown_exit_operation()
                raise
            else:self.owner._finish_exit_operation(ticket)
            return
        with self.client_lock:
            self.clients.add(request)
            self.request_tickets[request]=ticket
        try:super().process_request(request,address)
        except BaseException:
            # Thread.start may have failed after ownership changed. Keep
            # unknown sticky; do not release capacity/ticket on guesswork.
            self.owner._unknown_exit_operation()
            raise

    def process_request_thread(self,request,address):
        wrapped=None
        with self.client_lock:
            ticket=self.request_tickets.get(request)
        if ticket is None:
            self.owner._unknown_exit_operation()
            try:self.shutdown_request(request)
            except BaseException:self.owner._unknown_exit_operation()
            return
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
            try:
                # The ticket outlives the reply AND actual socket cleanup.
                self.shutdown_request(wrapped or request)
                with self.client_lock:
                    self.clients.discard(request);self.clients.discard(wrapped)
                    self.request_tickets.pop(request,None)
                self.slots.release()
            except BaseException:
                self.owner._unknown_exit_operation()
                raise
            else:self.owner._finish_exit_operation(ticket)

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
