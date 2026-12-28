import hashlib
import pytest
from admincenter.registration_contract_v2 import ContractPolicy
from registration_release_readiness_fixture import binding,check_fixture,COMMON,SCOPE
TERMS=b'fictional terms'; NOTICE=b'fictional privacy notice'; sha=lambda b:hashlib.sha256(b).hexdigest()
POLICY=ContractPolicy(True,'terms-2026-12-27',sha(TERMS),'privacy-2026-12-27',sha(NOTICE))
NOW=100000

def setup(phase='public'):
    kw=dict(phase=phase,commit='a'*40,tree='b'*40,artifact='c'*64,environment='d'*64,policy=POLICY,release_refs=('release-reviewed-1','pilot-reviewed-1','proxy-reviewed-1'))
    subject=binding(**kw)
    gates=COMMON | ({'pilot-consumed-verified'} if phase=='public' else set())
    receipts=[dict(gate=g,scope='synthetic-fixture-only',subject=subject,at=NOW-50,artifact=sha(g.encode()),status='CHECKED',backup_artifact=sha(b'backup-created') if g=='restore-rehearsed' else None) for g in sorted(gates)]
    return dict(**kw,terms_bytes=TERMS,privacy_notice_bytes=NOTICE,now=NOW,receipts=receipts)

@pytest.mark.parametrize('phase',['invite','public'])
def test_complete_synthetic_only(phase):
    r=check_fixture(**setup(phase)); assert r=={'scope':SCOPE,'complete':True,'issues':[]}; assert 'NO RELEASE AUTHORIZATION' in r['scope']

@pytest.mark.parametrize('field,value',[('terms_bytes',b'wrong'),('privacy_notice_bytes',b'wrong'),('commit','bad'),('tree',True),('phase','production'),('release_refs',('a','b',{})),('now',True),('receipts',None)])
def test_invalid_binding(field,value):
    kw=setup();kw[field]=value;assert not check_fixture(**kw)['complete']

@pytest.mark.parametrize('field,value',[('scope','production'),('subject','f'*64),('at',NOW+1),('at',NOW-86401),('at',True),('status',True),('artifact','bad'),('backup_artifact','f'*64)])
def test_invalid_receipt(field,value):
    kw=setup();kw['receipts'][0][field]=value;assert not check_fixture(**kw)['complete']

@pytest.mark.parametrize('case',['missing','duplicate','unknown','same-digest','restore-wrong-link','restore-before-backup','no-pilot'])
def test_bad_evidence(case):
    kw=setup(); rr=kw['receipts']; by={x['gate']:x for x in rr}
    if case=='missing':rr.pop()
    elif case=='duplicate':rr.append(dict(rr[0]))
    elif case=='unknown':rr[0]['gate']='unknown'
    elif case=='same-digest':rr[1]['artifact']=rr[0]['artifact']
    elif case=='restore-wrong-link':by['restore-rehearsed']['backup_artifact']='f'*64
    elif case=='restore-before-backup':by['restore-rehearsed']['at']=NOW-100
    else:rr.remove(by['pilot-consumed-verified'])
    assert not check_fixture(**kw)['complete']


def test_negative_receipt_time_near_epoch_rejected():
    kw=setup();kw["now"]=10
    for r in kw["receipts"]:r["at"]=-1
    assert not check_fixture(**kw)["complete"]
