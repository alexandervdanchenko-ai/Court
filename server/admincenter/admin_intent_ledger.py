"""Dormant local intent receipt ledger. No executor, no provider and no authorization mechanism."""
import re, hashlib, json
from dataclasses import dataclass
from types import MappingProxyType
OPERATIONS=MappingProxyType({
    'request_backup':('infrastructure','backup_plan_sha256'),
    'rehearse_restore':('infrastructure','backup_sha256'),
    'prepare_release':('product','release_review_sha256'),
    'site_preview':('website','site_change_request_sha256'),
    'site_publish':('website','site_change_request_sha256'),
})
MAX_TIME=253402300799
MAX_GRANT_AGE=300
SCHEMA='''CREATE TABLE admin_intents_v1 (
 operator_binding TEXT NOT NULL, request_id TEXT NOT NULL,
 receipt_id TEXT NOT NULL UNIQUE, domain TEXT NOT NULL,
 operation TEXT NOT NULL, reference_kind TEXT NOT NULL,
 reference_sha256 TEXT NOT NULL, recorded_at INTEGER NOT NULL,
 PRIMARY KEY(operator_binding, request_id))'''

@dataclass(frozen=True, repr=False)
class IntentGrant:
    operator_binding: str
    domain: str
    operation: str
    mfa_verified: bool
    verified_at: int
    expires_at: int

@dataclass(frozen=True, repr=False)
class Receipt:
    receipt_id: str
    domain: str
    operation: str
    reference_kind: str
    reference_sha256: str
    recorded_at: int
    status: str='recorded_only'


def _hex(value,n):
    return type(value) is str and re.fullmatch('[a-f0-9]{'+str(n)+'}',value) is not None

def _time(value): return type(value) is int and 0<=value<=MAX_TIME

def _authorize(grant,operation,now):
    if (type(grant) is not IntentGrant or type(operation) is not str or operation not in OPERATIONS or not _time(now)
        or not _hex(grant.operator_binding,64) or type(grant.domain) is not str or grant.domain != OPERATIONS[operation][0]
        or type(grant.operation) is not str or grant.operation != operation or grant.mfa_verified is not True
        or not _time(grant.verified_at) or not _time(grant.expires_at)
        or not grant.verified_at<=now<grant.expires_at or grant.expires_at-grant.verified_at>MAX_GRANT_AGE):
        raise PermissionError('intent not authorized')

def _schema_ok(db):
    row=db.execute("SELECT type,sql FROM main.sqlite_master WHERE name='admin_intents_v1'").fetchone()
    if row is None or tuple(row)!=('table',SCHEMA): raise RuntimeError('invalid ledger schema')
    # No extra tables are managed here. Fail closed if unexpected triggers are attached.
    if any(db.execute("SELECT 1 FROM "+schema+".sqlite_master WHERE type='trigger' AND tbl_name='admin_intents_v1'").fetchone() is not None for schema in ('main','temp')):
        raise RuntimeError('invalid ledger trigger')

def initialize(db):
    if db.in_transaction: raise RuntimeError('separate ledger transaction required')
    db.execute('BEGIN IMMEDIATE')
    try:
        row=db.execute("SELECT 1 FROM main.sqlite_master WHERE name='admin_intents_v1'").fetchone()
        if row is None: db.execute(SCHEMA)
        _schema_ok(db); db.commit()
    except BaseException:
        db.rollback(); raise

def record_intent(db,*,grant,operation,request_id,reference_sha256,now):
    """Trusted adapter must authenticate actual grant and reference provenance.
    Records only a local intent; never checks remote artefacts or executes anything.
    """
    _authorize(grant,operation,now)
    if not _hex(request_id,32) or not _hex(reference_sha256,64): raise ValueError('invalid intent reference')
    if db.in_transaction: raise RuntimeError('separate ledger transaction required')
    domain,kind=OPERATIONS[operation]; expected=(domain,operation,kind,reference_sha256)
    db.execute('BEGIN IMMEDIATE')
    try:
        _schema_ok(db)
        row=db.execute('''SELECT receipt_id,domain,operation,reference_kind,reference_sha256,recorded_at
            FROM main.admin_intents_v1 WHERE operator_binding=? AND request_id=?''',(grant.operator_binding,request_id)).fetchone()
        if row is not None:
            row=tuple(row)
            if row[1:5]!=expected: raise ValueError('idempotency conflict')
            if not _time(row[5]) or row[5]>now: raise RuntimeError('invalid existing receipt time')
            fields=(grant.operator_binding,request_id,*expected,row[5])
            rid=hashlib.sha256(json.dumps(fields,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
            if row[0]!=rid: raise RuntimeError('invalid existing receipt')
            result=Receipt(*row)
        else:
            fields=(grant.operator_binding,request_id,*expected,now)
            rid=hashlib.sha256(json.dumps(fields,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
            db.execute('INSERT INTO main.admin_intents_v1 VALUES (?,?,?,?,?,?,?,?)',(grant.operator_binding,request_id,rid,*expected,now))
            result=Receipt(rid,*expected,now)
        db.commit(); return result
    except BaseException:
        db.rollback(); raise
