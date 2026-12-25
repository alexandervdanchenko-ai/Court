"""Synthetic device proof/rekey fence, no route or live channel key agreement."""
import hashlib
import re
import secrets

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from admincenter.keys import canonical
from admincenter.mobile_authority import Unavailable, _normalize_sql
from admincenter.shared_link_sync import Conflict, _verify_schema
from durable_link_channel_lab import DurableLinkLab, _schema as _generation_schema, _digest

_TTL = 60
_HEX = re.compile(r"[0-9a-f]{64}")
_PENDING = """CREATE TABLE lab_link_pop_pending(
    owner INTEGER NOT NULL,
    role INTEGER NOT NULL CHECK(role IN (0,1)),
    generation BLOB NOT NULL CHECK(typeof(generation)='blob' AND length(generation)=32),
    fingerprint BLOB NOT NULL CHECK(typeof(fingerprint)='blob' AND length(fingerprint)=32),
    nonce_digest BLOB NOT NULL CHECK(typeof(nonce_digest)='blob' AND length(nonce_digest)=32),
    issued INTEGER NOT NULL CHECK(typeof(issued)='integer' AND issued>0),
    expires INTEGER NOT NULL CHECK(typeof(expires)='integer' AND expires>issued AND expires<=issued+60),
    PRIMARY KEY(owner,role), FOREIGN KEY(owner,role) REFERENCES lab_link_generation(owner,role) ON DELETE CASCADE
) WITHOUT ROWID"""
_BINDING = """CREATE TABLE lab_link_pop_binding(
    owner INTEGER NOT NULL,
    role INTEGER NOT NULL CHECK(role IN (0,1)),
    generation BLOB NOT NULL CHECK(typeof(generation)='blob' AND length(generation)=32),
    fingerprint BLOB NOT NULL CHECK(typeof(fingerprint)='blob' AND length(fingerprint)=32),
    PRIMARY KEY(owner,role), FOREIGN KEY(owner,role) REFERENCES lab_link_generation(owner,role) ON DELETE CASCADE
) WITHOUT ROWID"""


def _schema(db, initialize=False):
    _generation_schema(db)
    names = "('lab_link_pop_pending','lab_link_pop_binding')"
    if db.execute("SELECT 1 FROM sqlite_temp_master WHERE name COLLATE NOCASE IN "+names).fetchone():
        raise Unavailable()
    rows = db.execute("SELECT type,name,sql FROM main.sqlite_master WHERE name COLLATE NOCASE IN "+names+
                      " OR tbl_name COLLATE NOCASE IN "+names).fetchall()
    if not rows and initialize:
        db.execute(_PENDING)
        db.execute(_BINDING)
        return _schema(db)
    if {(kind,name):_normalize_sql(sql) for kind,name,sql in rows} != {
        ('table','lab_link_pop_pending'):_normalize_sql(_PENDING),
        ('table','lab_link_pop_binding'):_normalize_sql(_BINDING)}:
        raise Unavailable()
    for table in ('lab_link_pop_pending','lab_link_pop_binding'):
        if db.execute('PRAGMA main.foreign_key_check('+table+')').fetchone():
            raise Unavailable()


def _public(raw):
    if type(raw) is not bytes or len(raw)!=32:
        raise Unavailable()
    try:
        return Ed25519PublicKey.from_public_bytes(raw), hashlib.sha256(raw).digest()
    except ValueError:
        raise Unavailable() from None


def _transcript(owner, role, row, fingerprint, nonce, issued, expires):
    # The verifier reconstructs all fields, never takes owner/expiry from peer.
    return b'courtmonitor/lab-link-pop-rekey/1\0'+canonical({
        'owner':owner,'role':role,'generation':row['generation'].hex(),
        'session':row['session_digest'].hex(),'device':row['device_digest'].hex(),
        'fingerprint':fingerprint.hex(),'nonce':nonce,'issued':issued,'expires':expires,
    })


class ProofRekeyLab:
    """Only a trusted lab owner can explicitly enable and request rekey.
    The current durable generation is required; completion rotates it atomically
    and records a public-key fingerprint. No usable data-channel/AES key is
    issued. The old trusted bootstrap is not a production handshake.
    """
    def __init__(self, durable, *, enabled=False):
        if enabled is not True or not isinstance(durable,DurableLinkLab):
            raise Unavailable()
        self._durable=durable
        self._authority=durable._authority
        with self._authority._transaction() as db:
            _schema(db, initialize=True)

    def _current(self, db, token, device):
        _schema(db)
        _verify_schema(db)
        owner,until=self._durable._owner(token,device)
        role=int(token.startswith('pm2_'))
        row=db.execute('SELECT generation,session_digest,device_digest,issued,expires FROM lab_link_generation '
                       'WHERE owner=? AND role=?',(owner,role)).fetchone()
        now=self._authority.accounts.now()
        if (row is None or any(type(row[k]) is not bytes or len(row[k])!=32 for k in ('generation','session_digest','device_digest'))
                or row['session_digest']!=_digest('session',token) or row['device_digest']!=_digest('device',device)
                or type(row['issued']) is not int or type(row['expires']) is not int
                or not 0<row['issued']<=now<min(row['expires'],until) or row['expires']>row['issued']+900):
            raise Unavailable()
        return owner,role,row,now,until

    def begin(self, token, device, public, *, consent=False):
        if consent is not True:
            raise Unavailable()
        _,fingerprint=_public(public)
        nonce=secrets.token_hex(32)
        with self._authority._transaction() as db:
            owner,role,row,now,until=self._current(db,token,device)
            expires=min(now+_TTL,row['expires'],until)
            if expires<=now:
                raise Unavailable()
            db.execute('''INSERT INTO lab_link_pop_pending(owner,role,generation,fingerprint,nonce_digest,issued,expires)
                VALUES(?,?,?,?,?,?,?) ON CONFLICT(owner,role) DO UPDATE SET
                generation=excluded.generation,fingerprint=excluded.fingerprint,nonce_digest=excluded.nonce_digest,
                issued=excluded.issued,expires=excluded.expires''',
                (owner,role,row['generation'],fingerprint,_digest('pop-nonce',nonce),now,expires))
            transcript=_transcript(owner,role,row,fingerprint,nonce,now,expires)
        return nonce,transcript

    def complete(self, token, device, public, nonce, signature):
        verifier,fingerprint=_public(public)
        if type(nonce) is not str or not _HEX.fullmatch(nonce) or type(signature) is not bytes or len(signature)!=64:
            raise Unavailable()
        replacement=_digest('generation',secrets.token_hex(32))
        with self._authority._transaction() as db:
            owner,role,row,now,until=self._current(db,token,device)
            pending=db.execute('SELECT generation,fingerprint,nonce_digest,issued,expires FROM lab_link_pop_pending '
                               'WHERE owner=? AND role=?',(owner,role)).fetchone()
            if (pending is None or pending['generation']!=row['generation'] or pending['fingerprint']!=fingerprint
                    or pending['nonce_digest']!=_digest('pop-nonce',nonce) or type(pending['issued']) is not int
                    or type(pending['expires']) is not int or not row['issued']<=pending['issued']<=now<pending['expires']
                    or pending['expires']>min(pending['issued']+_TTL,row['expires'],until)):
                raise Conflict('Fresh proof required')
            transcript=_transcript(owner,role,row,fingerprint,nonce,pending['issued'],pending['expires'])
            try:
                verifier.verify(signature,transcript)
            except InvalidSignature:
                raise Unavailable() from None
            # Time/authority and generation still valid before writing. The
            # BEGIN IMMEDIATE prevents another writer changing this snapshot.
            _,_,fresh,now,until=self._current(db,token,device)
            if fresh['generation']!=row['generation'] or now>=pending['expires']:
                raise Conflict('Expired proof')
            db.execute('DELETE FROM lab_link_pop_pending WHERE owner=? AND role=?',(owner,role))
            db.execute('UPDATE lab_link_generation SET generation=?,nonce_digest=NULL,nonce_issued=NULL '
                       'WHERE owner=? AND role=?',(replacement,owner,role))
            db.execute('''INSERT INTO lab_link_pop_binding(owner,role,generation,fingerprint) VALUES(?,?,?,?)
                          ON CONFLICT(owner,role) DO UPDATE SET generation=excluded.generation,fingerprint=excluded.fingerprint''',
                       (owner,role,replacement,fingerprint))
        # Last local observation, not a promise of future delivery. No channel
        # key or access token is returned; the committed old handle is fenced.
        with self._authority._transaction() as db:
            owner,role,row,_,_=self._current(db,token,device)
            binding=db.execute('SELECT generation,fingerprint FROM lab_link_pop_binding WHERE owner=? AND role=?',
                               (owner,role)).fetchone()
            if row['generation']!=replacement or binding is None or tuple(binding)!=(replacement,fingerprint):
                raise Unavailable()
        return {'generation':replacement.hex(),'fingerprint':fingerprint.hex(),'expires':row['expires']}

    def bound(self, token, device, public):
        _,fingerprint=_public(public)
        with self._authority._transaction() as db:
            owner,role,row,_,_=self._current(db,token,device)
            binding=db.execute('SELECT generation,fingerprint FROM lab_link_pop_binding WHERE owner=? AND role=?',
                               (owner,role)).fetchone()
            return binding is not None and tuple(binding)==(row['generation'],fingerprint)
