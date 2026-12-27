"""Actual b65217 V2 client against canonical isolated V2 HTTP handlers."""
import pytest
from courtmon import account_registration as ACC, license as LIC
from cryptography.hazmat.primitives import serialization
from admincenter import keys
import test_public_free_registration as public

@pytest.fixture
def stage():
    fixture=public.PublicFreeRegistrationTests(methodName='test_multiple_customers_one_trial_each_and_owner_unchanged')
    fixture.setUp()
    try:yield fixture
    finally:fixture.doCleanups()

def test_native_register_reset_use_real_v2_contract(stage,monkeypatch):
    stage._seed_owner()
    app=stage._reopen_public(stage._public_env())
    calls=[]
    def transport(db,endpoint,body,token=None):
        assert db is None and token is None
        calls.append((endpoint,body))
        reply=stage._public_post(app.test_client(),endpoint,body)
        return reply.status_code,reply.get_json()
    monkeypatch.setattr(LIC,'COMMERCIAL_BUILD',True)
    monkeypatch.setattr(LIC,'DEFAULT_SERVER',public.ORIGIN)
    monkeypatch.setattr(LIC,'SERVER_PUBLIC_KEY_PEM',keys.load_private().public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo))
    monkeypatch.setattr(LIC,'_account_post',transport)
    email='native-public-fixture@example.invalid'
    assert ACC.fetch_registration_policy() is None
    assert not ACC.request_challenge(email,'register')[0]
    assert not stage.sent
    stage._consume_pilot()
    app=stage._reopen_public(stage._public_env())
    service=app.config['ACCOUNTS']
    assert service.db.execute('SELECT count(*) FROM personal_accounts').fetchone()[0]==2
    policy=ACC.fetch_registration_policy();assert policy is not None
    accepted={'policy':policy,'terms_accepted':True,'privacy_acknowledged':True}
    first='synthetic-initial-password-123';second='synthetic-recovery-password-456'
    assert ACC.request_challenge(email.upper(),'register',**accepted)[0]
    assert calls[-1]==('/api/account/register',{'email':email,'acceptance':public.ACCEPTANCE})
    assert stage.sent[-1][:2]==(email,'register')
    confirmation=ACC.parse_confirmation(public.ORIGIN+'/account/verify#token='+stage.sent[-1][2],'register')
    assert confirmation
    assert service.db.execute('SELECT count(*) FROM personal_accounts').fetchone()[0]==2
    assert ACC.complete_challenge(confirmation,first,'register',**accepted)[0]
    account=service.db.execute('SELECT id,created_at,trial_until FROM personal_accounts WHERE email=?',(email,)).fetchone()
    assert account[2]-account[1]==7*86400
    evidence=service.db.execute('SELECT * FROM registration_contract_acceptance_v2 WHERE account_id=?',(account[0],)).fetchone()
    assert evidence['terms_sha256']==public.ACCEPTANCE['terms']['sha256']
    assert evidence['privacy_notice_sha256']==public.ACCEPTANCE['privacy_notice']['sha256']
    assert not ACC.complete_challenge(confirmation,first,'register',**accepted)[0]
    assert service.db.execute('SELECT count(*) FROM personal_accounts').fetchone()[0]==3
    c=app.test_client()
    install='a'*32
    login=stage._public_post(c,'/api/account/desktop/login',{'email':email,'password':first,'install_id':install})
    assert login.status_code==200 and login.json['state']=='active'
    payload=LIC.verify_blob(login.json['license'])
    assert payload and payload['install_id']==install and payload['account_kind']=='personal'
    assert ACC.request_challenge(email,'reset')[0]
    assert stage.sent[-1][:2]==(email,'reset')
    link=ACC.parse_confirmation(public.ORIGIN+'/account/reset#token='+stage.sent[-1][2],'reset')
    assert ACC.complete_challenge(link,second,'reset')[0]
    assert stage._public_post(c,'/api/account/login',{'email':email,'password':first}).status_code==401
    assert stage._public_post(c,'/api/account/login',{'email':email,'password':second}).status_code==200
    old=c.post('/api/account/desktop/lease',headers={'Authorization':'Bearer '+login.json['token'],'Origin':public.ORIGIN,'X-CourtMonitor-Client-IP':'192.0.2.31'},environ_overrides={'REMOTE_ADDR':'127.0.0.1'},base_url=public.ORIGIN,json={'install_id':install})
    assert old.status_code==403 and old.json['state']=='replaced'
    assert stage._public_post(c,'/api/account/checkout',{}).status_code==404
    stage._owner_unchanged(app)
