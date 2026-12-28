import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import pytest
from admincenter.admin_intent_ledger import IntentGrant,initialize,record_intent,OPERATIONS
NOW=2000
OP='request_backup'
G=IntentGrant('a'*64,'infrastructure',OP,True,NOW-3,NOW+30)
REF='b'*64; RID='c'*32

def call(db,**kw):
    params=dict(grant=G,operation=OP,request_id=RID,reference_sha256=REF,now=NOW);params.update(kw)
    return record_intent(db,**params)
@pytest.fixture
def db():
    c=sqlite3.connect(':memory:');initialize(c);yield c;c.close()

def count(db):return db.execute('SELECT count(*) FROM admin_intents_v1').fetchone()[0]

def test_exact_retry(db):
    a=call(db); b=call(db,now=NOW+1); assert a==b and a.status=='recorded_only' and count(db)==1

@pytest.mark.parametrize('bad',[dict(reference_sha256='d'*64),dict(operation='rehearse_restore',grant=replace(G,operation='rehearse_restore'))])
def test_conflicting_retry(db,bad):
    call(db)
    with pytest.raises(ValueError):call(db,**bad)
    assert count(db)==1

@pytest.mark.parametrize('bad',[replace(G,domain='product'),replace(G,operation='prepare_release'),replace(G,mfa_verified=False),replace(G,mfa_verified=1),replace(G,expires_at=NOW),replace(G,verified_at=NOW+1),replace(G,expires_at=NOW+301),replace(G,operator_binding='not-id')])
def test_unauthorized(db,bad):
    with pytest.raises(PermissionError):call(db,grant=bad)
    assert count(db)==0

@pytest.mark.parametrize('bad',[{'reference_sha256':'https://example.invalid/x'}, {'reference_sha256':'../backup'}, {'request_id':'path/name'}, {'operation':'shell'}])
def test_no_arbitrary_inputs(db,bad):
    with pytest.raises((ValueError,PermissionError)):call(db,**bad)
    assert count(db)==0

@pytest.mark.parametrize('op',list(OPERATIONS))
def test_fixed_operation(db,op):
    domain,kind=OPERATIONS[op]; r=call(db,grant=replace(G,domain=domain,operation=op),operation=op);assert r.domain==domain and r.reference_kind==kind and r.status=='recorded_only'

def test_distinct_operators(db):
    assert call(db).receipt_id != call(db,grant=replace(G,operator_binding='d'*64)).receipt_id
    assert count(db)==2

def test_durable_reopen(tmp_path):
    p=tmp_path/'ledger.sqlite';c=sqlite3.connect(p);initialize(c);r=call(c);c.close();c=sqlite3.connect(p);initialize(c);assert call(c,now=NOW+1)==r and count(c)==1;c.close()

def test_same_key_two_connections(tmp_path):
    p=tmp_path/'ledger.sqlite';db=sqlite3.connect(p);initialize(db);db.close()
    def run(_):
        c=sqlite3.connect(p,timeout=5);r=call(c);c.close();return r
    with ThreadPoolExecutor(max_workers=2) as pool:a,b=pool.map(run,(0,1))
    assert a==b; c=sqlite3.connect(p);assert count(c)==1;c.close()

def test_schema_mismatch(tmp_path):
    c=sqlite3.connect(tmp_path/'bad.sqlite');c.execute('CREATE TABLE admin_intents_v1 (bad TEXT)')
    with pytest.raises(RuntimeError):initialize(c)
    c.close()

def test_transaction_refused(db):
    db.execute('BEGIN')
    with pytest.raises(RuntimeError): call(db)
    db.rollback();assert count(db)==0

def test_invalid_existing_receipt(db):
    call(db);db.execute("UPDATE admin_intents_v1 SET receipt_id='fake'");db.commit()
    with pytest.raises(RuntimeError):call(db)


def test_retry_requires_current_grant(db):
    call(db)
    with pytest.raises(PermissionError):call(db,grant=replace(G,expires_at=NOW))
    with pytest.raises(PermissionError):call(db,grant=replace(G,domain='website'))
    assert count(db)==1

def test_temp_shadow_not_used(db):
    db.execute('CREATE TEMP TABLE admin_intents_v1 (bad TEXT)')
    assert call(db).status=='recorded_only'
    assert db.execute('SELECT count(*) FROM main.admin_intents_v1').fetchone()[0]==1
    assert db.execute('SELECT count(*) FROM temp.admin_intents_v1').fetchone()[0]==0

@pytest.mark.parametrize('kind',['', 'TEMP '])
def test_attached_ledger_trigger_rejected(db,kind):
    db.execute('CREATE '+kind+'TRIGGER unexpected AFTER INSERT ON main.admin_intents_v1 BEGIN SELECT 1; END')
    with pytest.raises(RuntimeError): call(db)
    assert count(db)==0
