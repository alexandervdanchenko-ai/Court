"""Synthetic signed X25519+Ed25519 handshake; no production route or key store."""
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import secrets
from threading import Lock
from time import monotonic

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from admincenter.keys import canonical
from admincenter.mobile_authority import Unavailable, _normalize_sql
from admincenter.shared_link_sync import Conflict, _verify_schema
from courtmon import sync
from durable_link_channel_lab import DurableLinkLab, _digest
from durable_link_pop_lab import _schema as _pop_schema, _public

_TTL=60
_DOMAIN=b'courtmonitor/lab-authenticated-link/1\0'
_TABLE="""CREATE TABLE lab_link_handshake(
    owner INTEGER NOT NULL REFERENCES personal_accounts(id) ON DELETE CASCADE,
    role INTEGER NOT NULL CHECK(role IN (0,1)),
    transcript BLOB NOT NULL CHECK(typeof(transcript)='blob' AND length(transcript)=32),
    nonce_digest BLOB NOT NULL CHECK(typeof(nonce_digest)='blob' AND length(nonce_digest)=32),
    issued INTEGER NOT NULL CHECK(typeof(issued)='integer' AND issued>0),
    expires INTEGER NOT NULL CHECK(typeof(expires)='integer' AND expires>issued AND expires<=issued+60),
    PRIMARY KEY(owner,role)
) WITHOUT ROWID"""
_INDEX='CREATE INDEX lab_link_handshake_expiry ON lab_link_handshake(expires,owner,role)'


def _schema(db, initialize=False):
    _pop_schema(db)
    names="('lab_link_handshake','lab_link_handshake_expiry')"
    if db.execute('SELECT 1 FROM sqlite_temp_master WHERE name COLLATE NOCASE IN '+names).fetchone():
        raise Unavailable()
    rows=db.execute('SELECT type,name,sql FROM main.sqlite_master WHERE name COLLATE NOCASE IN '+names+
                    ' OR tbl_name COLLATE NOCASE IN '+names+" OR tbl_name='lab_link_handshake' COLLATE NOCASE").fetchall()
    if not rows and initialize:
        db.execute(_TABLE);db.execute(_INDEX)
        return _schema(db)
    if {(k,n):_normalize_sql(s) for k,n,s in rows}!={('table','lab_link_handshake'):_normalize_sql(_TABLE),
        ('index','lab_link_handshake_expiry'):_normalize_sql(_INDEX)}:
        raise Unavailable()
    if db.execute('PRAGMA main.foreign_key_check(lab_link_handshake)').fetchone():
        raise Unavailable()


def _transcript(data):return _DOMAIN+canonical(data)
def _hash(data):return hashlib.sha256(data).digest()
def _keys(private, public, transcript):
    try:shared=private.exchange(X25519PublicKey.from_public_bytes(public))
    except (ValueError,TypeError):raise Unavailable() from None
    # Separate directional AES-256 keys, bound to signed transcript hash.
    return tuple(HKDF(algorithm=hashes.SHA256(),length=32,salt=_hash(transcript),
                      info=_DOMAIN+label).derive(shared) for label in (b'client-to-server',b'server-to-client'))


@dataclass(repr=False)
class _Pending:
    data: dict
    transcript: bytes
    client_sign: Ed25519PublicKey
    server_eph: X25519PrivateKey
    deadline: float


class EncryptedPopLab:
    """New proof-only path; never calls the old trusted channel() method.
    A pinned Ed25519 identity authenticates the synthetic server challenge.
    Pending ephemeral X25519 keys exist only in this object, not SQLite.
    """
    def __init__(self,durable,server_sign,*,enabled=False):
        if enabled is not True or not isinstance(durable,DurableLinkLab) or not isinstance(server_sign,Ed25519PrivateKey):
            raise Unavailable()
        self._durable=durable;self._authority=durable._authority;self._sign=server_sign
        self._lock=Lock();self._pending=OrderedDict()
        with self._authority._transaction() as db:
            # Initialize old lab schemas explicitly, no application migration.
            _pop_schema(db,initialize=True);_schema(db,initialize=True)

    def _identity(self,db,token,device):
        _schema(db);_verify_schema(db)
        owner,until=self._durable._owner(token,device)
        role=int(token.startswith('pm2_'));now=self._authority.accounts.now()
        session=_digest('session',token);device_hash=_digest('device',device)
        row=db.execute('SELECT generation,session_digest,device_digest,issued,expires FROM lab_link_generation '
                       'WHERE owner=? AND role=?',(owner,role)).fetchone()
        if row is not None and (any(type(row[k]) is not bytes or len(row[k])!=32 for k in ('generation','session_digest','device_digest'))
                               or type(row['issued']) is not int or type(row['expires']) is not int
                               or not 0<row['issued']<row['expires']<=row['issued']+900):
            raise Unavailable()
        if not 0<now<until<2**63:raise Unavailable()
        return owner,role,session,device_hash,row,now,until

    def _sweep(self):
        now=monotonic()
        for _ in range(min(16,len(self._pending))):
            slot,pending=self._pending.popitem(last=False)
            if now<pending.deadline:self._pending[slot]=pending

    def begin(self,token,device,client_public,client_eph,*,consent=False):
        if consent is not True or type(client_eph) is not bytes or len(client_eph)!=32:
            raise Unavailable()
        verifier,fingerprint=_public(client_public)
        server_eph=X25519PrivateKey.generate();server_id=self._sign.public_key().public_bytes_raw()
        nonce=secrets.token_hex(32);replacement=_digest('generation',secrets.token_hex(32))
        with self._authority._transaction() as db:
            owner,role,session,device_hash,row,now,until=self._identity(db,token,device)
            # A same-session rekey does not extend an existing live grant;
            # initial/expired or authorized replacement uses current authority.
            grant=min(now+900,until)
            if row is not None and row['session_digest']==session and row['device_digest']==device_hash and now<row['expires']:
                grant=min(grant,row['expires'])
            expires=min(now+_TTL,grant)
            data={'owner':owner,'role':role,'session':session.hex(),'device':device_hash.hex(),
                  'previous':row['generation'].hex() if row is not None else None,
                  'generation':replacement.hex(),'fingerprint':fingerprint.hex(),
                  'client_eph':client_eph.hex(),'server_eph':server_eph.public_key().public_bytes_raw().hex(),
                  'server_fingerprint':_hash(server_id).hex(),'nonce':nonce,'issued':now,'expires':expires,'grant_expires':grant}
            transcript=_transcript(data)
            signature=self._sign.sign(b"server/1\0"+transcript)
            db.execute('DELETE FROM lab_link_handshake WHERE (owner,role) IN '
                       '(SELECT owner,role FROM lab_link_handshake WHERE expires<=? ORDER BY expires,owner,role LIMIT 16)',(now,))
            db.execute('''INSERT INTO lab_link_handshake(owner,role,transcript,nonce_digest,issued,expires) VALUES(?,?,?,?,?,?)
                          ON CONFLICT(owner,role) DO UPDATE SET transcript=excluded.transcript,nonce_digest=excluded.nonce_digest,
                          issued=excluded.issued,expires=excluded.expires''',
                       (owner,role,_hash(transcript),_digest('handshake-nonce',nonce),now,expires))
        with self._lock:
            self._sweep();self._pending[(owner,role)]=_Pending(data,transcript,verifier,server_eph,monotonic()+expires-now)
        return dict(data),signature

    def complete(self,token,device,nonce,client_signature):
        if type(nonce) is not str or len(nonce)!=64 or any(c not in '0123456789abcdef' for c in nonce) or type(client_signature) is not bytes or len(client_signature)!=64:
            raise Unavailable()
        with self._authority._transaction() as db:
            owner,role,session,device_hash,old,now,until=self._identity(db,token,device)
            with self._lock:
                self._sweep();pending=self._pending.get((owner,role))
            if pending is None or monotonic()>=pending.deadline:
                raise Conflict('Fresh handshake required')
            d=pending.data
            row=db.execute('SELECT transcript,nonce_digest,issued,expires FROM lab_link_handshake WHERE owner=? AND role=?',(owner,role)).fetchone()
            if (row is None or tuple(row)!=(_hash(pending.transcript),_digest('handshake-nonce',nonce),d['issued'],d['expires'])
                    or nonce!=d['nonce'] or d['session']!=session.hex() or d['device']!=device_hash.hex()
                    or d['previous']!=(old['generation'].hex() if old is not None else None)
                    or not d['issued']<=now<d['expires']<=d['grant_expires']<=until):
                raise Conflict('Fresh handshake required')
            try:pending.client_sign.verify(client_signature,b"client/1\0"+pending.transcript)
            except InvalidSignature:raise Unavailable() from None
            request_key,response_key=_keys(pending.server_eph,bytes.fromhex(d['client_eph']),pending.transcript)
            replacement=bytes.fromhex(d['generation']);fingerprint=bytes.fromhex(d['fingerprint'])
            # New grant atomically replaces old generation and pending nonce.
            # Note stored issue uses signed challenge issue, never extends expiry.
            expires=d['grant_expires'];issued=d['issued']
            db.execute('DELETE FROM lab_link_handshake WHERE owner=? AND role=?',(owner,role))
            db.execute('''INSERT INTO lab_link_generation(owner,role,generation,session_digest,device_digest,issued,expires)
                         VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner,role) DO UPDATE SET generation=excluded.generation,
                         session_digest=excluded.session_digest,device_digest=excluded.device_digest,issued=excluded.issued,
                         expires=excluded.expires,nonce_digest=NULL,nonce_issued=NULL''',
                       (owner,role,replacement,session,device_hash,issued,expires))
            db.execute('DELETE FROM lab_link_pop_pending WHERE owner=? AND role=?',(owner,role))
            db.execute('''INSERT INTO lab_link_pop_binding(owner,role,generation,fingerprint) VALUES(?,?,?,?)
                         ON CONFLICT(owner,role) DO UPDATE SET generation=excluded.generation,fingerprint=excluded.fingerprint''',
                       (owner,role,replacement,fingerprint))
            confirmation=sync.seal(response_key,{'generation':d['generation'],'transcript':_hash(pending.transcript).hex()})
            if not issued<=self._authority.accounts.now()<d['expires'] or monotonic()>=pending.deadline:raise Conflict('Expired handshake')
        with self._lock:
            if self._pending.get((owner,role)) is pending:self._pending.pop((owner,role),None)
        def bound(db):
            _schema(db)
            binding=db.execute('SELECT generation,fingerprint FROM lab_link_pop_binding WHERE owner=? AND role=?',(owner,role)).fetchone()
            if binding is None or tuple(binding)!=(replacement,fingerprint):raise Unavailable()
        # Last local authentication after commit, before issuing closures.
        with self._authority._transaction() as db:
            current,r,ss,dd,row,now,until=self._identity(db,token,device)
            if (current,r,ss,dd)!=(owner,role,session,device_hash) or row is None or row['generation']!=replacement or not issued<=now<min(d['expires'],until):raise Unavailable()
            bound(db)
        _,challenge,exchange=self._durable._bound_handle(token,device,owner,role,replacement,session,device_hash,
            issued,expires,request_key,self._durable._channel_handler(),response_key=response_key,verify_bound=bound)
        # Only encrypted confirmation and injected lab transport; never AES keys.
        return confirmation,challenge,exchange


class SyntheticPeer:
    """Client side test harness. Pin trusted server before signing. No network."""
    def __init__(self,token,device,owner,server_public):
        self.token=token;self.device=device;self.owner=owner;self._pin=server_public
        self._sign=Ed25519PrivateKey.generate();self._eph=X25519PrivateKey.generate()
        self.public=self._sign.public_key().public_bytes_raw();self.eph=self._eph.public_key().public_bytes_raw()
    def approve(self,data,signature,now):
        if type(data) is not dict or set(data)!={'owner','role','session','device','previous','generation','fingerprint','client_eph','server_eph','server_fingerprint','nonce','issued','expires','grant_expires'}:
            raise Unavailable()
        transcript=_transcript(data)
        try:Ed25519PublicKey.from_public_bytes(self._pin).verify(signature,b"server/1\0"+transcript)
        except (InvalidSignature,ValueError):raise Unavailable() from None
        if (data['owner']!=self.owner or data['role']!=int(self.token.startswith('pm2_')) or data['session']!=_digest('session',self.token).hex()
                or data['device']!=_digest('device',self.device).hex() or data['fingerprint']!=_hash(self.public).hex()
                or data['client_eph']!=self.eph.hex() or data['server_fingerprint']!=_hash(self._pin).hex()
                or not data['issued']<=now<data['expires']<=data['grant_expires']<=data['issued']+900):raise Unavailable()
        self._request,self._response=_keys(self._eph,bytes.fromhex(data['server_eph']),transcript)
        self._expected={'generation':data['generation'],'transcript':_hash(transcript).hex()}
        return self._sign.sign(b"client/1\0"+transcript)
    def accept(self,transport):
        confirmation,challenge,exchange=transport
        if sync.unseal(self._response,confirmation)!=self._expected:raise Unavailable()
        self.challenge=challenge;self.exchange=exchange
    def packet(self,*op):return sync.seal(self._request,[self.challenge(),list(op)])
    def send(self,packet):
        result=sync.unseal(self._response,self.exchange(packet))
        if result['reply_to']!=_hash(packet.encode('ascii')).hex():raise Unavailable()
        return result['result']
    def call(self,*op):return self.send(self.packet(*op))
