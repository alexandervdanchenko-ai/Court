"""Offline exact accounts.py Flask route / SQLite integration; no real mail."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timezone
from flask import Flask
from admincenter import accounts, owner_complimentary as Owner
from admincenter.registration_acceptance import Policy, AcceptanceError
from admincenter.storage import Storage

EMAIL='ordinary-fixture@example.invalid'
OTHER='another-fixture@example.invalid'
OWNER='owner-fixture@example.invalid'
P='fixture-only-long-password'
NOW=1800000000
OFFER=b'fictional offer v1'; CONSENT=b'fictional consent v1'
def sha(b): return hashlib.sha256(b).hexdigest()
def policy(v, o, c): return Policy(True, 'fixture-offer-'+v,sha(o),'fixture-consent-'+v,sha(c))

def acceptance(preview):
    return {k:{'accepted':True,'version':v['version'],'sha256':v['sha256']} for k,v in preview.items()}

class ConsentRouteTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='cm-consent-integration-'); self.addCleanup(temp.cleanup)
        self.st=Storage(Path(temp.name)/'synthetic.sqlite'); self.addCleanup(self.st.close_current)
        self.sent=[]; self.now=NOW
        self.open_app()

    def open_app(self):
        self.app=Flask(__name__); self.app.testing=True
        self.app.config['PUBLIC_BASE_URL']='https://court.example.invalid'
        accounts.register_accounts(self.app,self.st,mailer=lambda *args:self.sent.append(args),clock=lambda:self.now)
        self.service=self.app.config['ACCOUNTS']; self.client=self.app.test_client(); self.c=self.st.conn

    def enable(self,v='v1',o=OFFER,c=CONSENT):
        self.service.configure_ordinary_registration(policy(v,o,c),offer_bytes=o,consent_bytes=c)
        response=self.post('/register',{'policy_preview':True})
        self.assertEqual(response.status_code,200)
        preview=response.json['registration_policy']
        self.assertEqual(preview['offer']['text'].encode(),o)
        self.assertEqual(preview['consent']['text'].encode(),c)
        return acceptance(preview)

    def post(self,path,body,client=None):
        return (client or self.client).post('/api/account'+path,json=body,base_url='https://court.example.invalid')

    def count(self,t): return self.c.execute('SELECT count(*) FROM '+t).fetchone()[0]

    def create_challenge(self,a,email=EMAIL,client=None):
        r=self.post('/register',{'email':email,'acceptance':a},client)
        self.assertEqual(r.status_code,202); self.assertEqual(self.sent[-1][:2],(email,'register'))
        return self.sent[-1][2]

    def verify(self,t,a,client=None): return self.post('/verify',{'token':t,'password':P,'acceptance':a},client)

    def test_default_no_public_signup_no_write(self):
        before=self.c.total_changes
        self.assertEqual(self.post('/register',{'policy_preview':True}).status_code,503)
        self.assertEqual(self.post('/register',{'email':EMAIL}).status_code,202)
        self.assertEqual(self.verify('a'*43,{}).status_code,400)
        self.assertEqual(self.c.total_changes,before); self.assertEqual(self.sent,[])
        self.assertEqual(self.count('personal_accounts'),0)

    def test_preview_has_only_public_policy_bytes_no_side_effects(self):
        self.enable(); before=self.c.total_changes
        r=self.post('/register',{'policy_preview':True}); self.assertEqual(r.status_code,200)
        self.assertEqual(set(r.json),{'registration_policy'})
        self.assertEqual(set(r.json['registration_policy']),{'offer','consent'})
        for v in r.json['registration_policy'].values(): self.assertEqual(set(v),{'version','sha256','text'})
        self.assertEqual(r.headers['Cache-Control'],'no-store')
        self.assertEqual(self.c.total_changes,before); self.assertEqual(self.sent,[])
        self.assertEqual(self.count('registration_acceptance'),0)

    def test_both_fixture_gates_preserve_registration_boundaries(self):
        a=self.enable()
        self.app.config['COURTMON_TRUST_LOCAL_CLIENT_IP']=True
        before=self.c.total_changes
        # Preview has no identity or DB write, even without forwarding metadata.
        self.assertEqual(self.post('/register',{'policy_preview':True}).status_code,200)
        self.assertEqual(self.c.total_changes,before)
        body={'email':EMAIL,'acceptance':a}
        local={'REMOTE_ADDR':'127.0.0.1'}
        self.assertEqual(self.client.post('/api/account/register',json=body,environ_overrides=local).status_code,400)
        self.assertEqual(self.c.total_changes,before)
        headers={'X-CourtMonitor-Client-IP':'192.0.2.18'}
        self.assertEqual(self.client.post('/api/account/register',json=body,environ_overrides=local,headers=headers).status_code,202)
        self.assertEqual(len(self.sent),1)
        token=self.sent[-1][2]
        # Valid current acknowledgement and independently verified email together.
        r=self.client.post('/api/account/verify',json={'token':token,'password':P,'acceptance':a},environ_overrides=local,headers=headers)
        self.assertEqual(r.status_code,200)
        self.assertEqual(self.count('registration_acceptance'),1)
        self.assertEqual(self.count('personal_accounts'),1)

    def test_activation_rejects_bad_bytes_and_unreviewed(self):
        p=policy('v1',OFFER,CONSENT)
        with self.assertRaises(AcceptanceError): self.service.configure_ordinary_registration(p,offer_bytes=b'changed',consent_bytes=CONSENT)
        with self.assertRaises(AcceptanceError): self.service.configure_ordinary_registration(Policy(False,p.offer_version,p.offer_sha256,p.consent_version,p.consent_sha256),offer_bytes=OFFER,consent_bytes=CONSENT)
        self.assertEqual(self.post('/register',{'policy_preview':True}).status_code,503)
        self.assertEqual(self.sent,[])

    def test_challenge_missing_or_false_acceptance_refused_before_email(self):
        a=self.enable(); before=self.c.total_changes
        for bad in (None,{'offer':a['offer']},{**a,'consent':{**a['consent'],'accepted':False}}):
            with self.subTest(bad=bad):
                self.assertEqual(self.post('/register',{'email':EMAIL,'acceptance':bad}).status_code,400)
                self.assertEqual(self.c.total_changes,before)
        self.assertEqual(self.sent,[]); self.assertEqual(self.count('account_challenges'),0)

    def test_native_web_verify_same_account_and_exact_trial(self):
        a=self.enable(); native=self.app.test_client(); web=self.app.test_client()
        token=self.create_challenge(a,client=native)
        self.assertEqual(self.count('registration_acceptance'),0); self.assertEqual(self.count('personal_accounts'),0)
        self.now+=120 # email ownership verification, not challenge time, starts trial
        self.assertEqual(self.verify(token,a,web).status_code,200)
        account=self.service._account(EMAIL)
        self.assertEqual(account['created_at'],self.now); self.assertEqual(account['trial_until'],self.now+7*86400)
        row=self.c.execute('SELECT * FROM registration_acceptance WHERE account_id=?',(account['id'],)).fetchone()
        self.assertEqual(row['accepted_at'],self.now); self.assertEqual(row['offer_sha256'],sha(OFFER)); self.assertEqual(row['consent_sha256'],sha(CONSENT))
        self.assertEqual(self.verify(token,a,native).status_code,400)
        self.assertEqual(self.count('personal_accounts'),1); self.assertEqual(self.count('firms'),1)
        native_login=self.post('/login',{'email':EMAIL,'password':P},native); self.assertEqual(native_login.status_code,200)
        web_login=web.post('/api/account/browser/login',json={'email':EMAIL,'password':P},base_url='https://court.example.invalid',headers={'Origin':'https://court.example.invalid'})
        self.assertEqual(web_login.status_code,200)
        np=native.get('/api/account/me',base_url='https://court.example.invalid',headers={'Authorization':'Bearer '+native_login.json['token']})
        wp=web.get('/api/account/me',base_url='https://court.example.invalid')
        self.assertEqual(np.status_code,200); self.assertEqual(wp.status_code,200)
        self.assertEqual(np.json,wp.json); self.assertEqual(np.json['subscription_kind'],'trial'); self.assertTrue(np.json['trial_active'])
        self.now=account['trial_until']; self.assertFalse(self.service.profile(account)['active'])
        self.assertEqual(self.count('registration_acceptance'),1)

    def test_stale_policy_after_restart_does_not_consume_challenge(self):
        a=self.enable(); token=self.create_challenge(a)
        self.open_app(); b=self.enable('v2',b'fictional revised offer',b'fictional revised consent')
        before=self.c.total_changes
        self.assertEqual(self.verify(token,a).status_code,400)
        self.assertEqual(self.c.total_changes,before); self.assertEqual(self.count('account_challenges'),1)
        self.assertEqual(self.count('personal_accounts'),0); self.assertEqual(self.count('registration_acceptance'),0)
        self.assertEqual(self.verify(token,b).status_code,200)
        self.assertEqual(self.c.execute('SELECT offer_version FROM registration_acceptance').fetchone()[0],'fixture-offer-v2')

    def test_evidence_failure_rolls_back_firm_account_and_challenge(self):
        a=self.enable(); token=self.create_challenge(a)
        self.c.execute("CREATE TRIGGER evidence_failure BEFORE INSERT ON registration_acceptance BEGIN SELECT RAISE(ABORT,'fixture refusal'); END")
        self.c.commit()
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError): self.verify(token,a)
        self.assertEqual(self.count('firms'),0); self.assertEqual(self.count('personal_accounts'),0)
        self.assertEqual(self.count('registration_acceptance'),0); self.assertEqual(self.count('account_challenges'),1)

    def test_owner_invite_unchanged_no_fake_acceptance(self):
        key=b'fixture-only-fingerprint-not-production'
        def fp(email): return Owner.fingerprint(email,key)
        self.service.configure_owner_enrollment(fp)
        self.assertEqual(self.post('/register',{'policy_preview':True}).status_code,503)
        with self.assertRaises(ValueError): self.service.configure_ordinary_registration(policy('v1',OFFER,CONSENT),offer_bytes=OFFER,consent_bytes=CONSENT)
        self.c.execute('BEGIN IMMEDIATE'); Owner.install_schema(self.c)
        Owner.authorize_locked(self.c,email_fingerprint=fp(OWNER),authorization_ref='fixture',now=self.now); self.c.commit()
        self.assertEqual(self.post('/register',{'email':OTHER}).status_code,202); self.assertEqual(self.sent,[])
        self.assertEqual(self.post('/register',{'email':OWNER}).status_code,202)
        self.assertEqual(self.post('/verify',{'token':self.sent[-1][2],'password':P}).status_code,200)
        account=self.service._account(OWNER)
        self.assertEqual(Owner.grant_state(self.c,account['firm_id']),'active')
        self.assertIsNone(self.c.execute("SELECT name FROM sqlite_master WHERE name='registration_acceptance'").fetchone())

    def test_login_and_reset_after_ordinary_signup_closed(self):
        a=self.enable(); self.assertEqual(self.verify(self.create_challenge(a),a).status_code,200)
        prior=tuple(self.c.execute('SELECT * FROM registration_acceptance').fetchone())
        self.open_app()
        self.assertEqual(self.post('/login',{'email':EMAIL,'password':P}).status_code,200)
        self.assertEqual(self.post('/reset',{'email':EMAIL}).status_code,202)
        token=self.sent[-1][2]
        self.assertEqual(self.post('/reset/complete',{'token':token,'password':'fixture-new-long-password'}).status_code,200)
        self.assertEqual(tuple(self.c.execute('SELECT * FROM registration_acceptance').fetchone()),prior)
        self.assertEqual(self.post('/login',{'email':EMAIL,'password':'fixture-new-long-password'}).status_code,200)

if __name__=='__main__': unittest.main()
