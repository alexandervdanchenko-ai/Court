"""Synthetic Flask rendering on exact 099107f account service; no real mail."""
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import tempfile
import unittest
from flask import Flask
from admincenter.accounts import register_accounts
from admincenter.account_pages import register_account_pages
from admincenter.registration_acceptance import Policy
from admincenter.storage import Storage

OFFER='Фиктивная оферта <img src=x onerror=alert(1)>'.encode()
CONSENT='Отдельное фиктивное согласие <script>literal</script>'.encode()
def sha(b): return hashlib.sha256(b).hexdigest()
POLICY=Policy(True,'fixture-offer-v1',sha(OFFER),'fixture-consent-v1',sha(CONSENT))

class Parsed(HTMLParser):
    def __init__(self,body):
        super().__init__();self.ids={};self.meta={};self.scripts=[];self.feed(body)
    def handle_starttag(self,tag,attrs):
        a=dict(attrs)
        if 'id' in a:self.ids[a['id']]=(tag,a)
        if tag=='meta' and 'name' in a:self.meta[a['name']]=a.get('content')
        if tag=='script':self.scripts.append(a.get('src'))

class PolicyPages(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='cm-web-policy-');self.addCleanup(temp.cleanup)
        self.storage=Storage(Path(temp.name)/'synthetic.sqlite');self.addCleanup(self.storage.close_current)
        self.sent=[];self.app=Flask(__name__);self.app.testing=True
        register_accounts(self.app,self.storage,mailer=lambda *args:self.sent.append(args),clock=lambda:1800000000)
        register_account_pages(self.app);self.service=self.app.config['ACCOUNTS'];self.client=self.app.test_client();self.db=self.storage.conn
    def page(self,route):
        r=self.client.get(route);self.assertEqual(r.status_code,200)
        self.assertEqual(r.headers['Cache-Control'],'no-store');self.assertEqual(r.headers['Referrer-Policy'],'no-referrer')
        self.assertIn("script-src 'self'",r.headers['Content-Security-Policy'])
        self.assertNotIn("unsafe-inline",r.headers['Content-Security-Policy'])
        return Parsed(r.get_data(as_text=True)),r.get_data(as_text=True)
    def enable(self): self.service.configure_ordinary_registration(POLICY,offer_bytes=OFFER,consent_bytes=CONSENT)
    def assert_panel(self,p,text):
        self.assertIn('hidden',p.ids['registration-policy'][1])
        for id in ('accept-offer','accept-consent'):
            tag,a=p.ids[id];self.assertEqual(tag,'input');self.assertEqual(a['type'],'checkbox');self.assertIn('disabled',a);self.assertNotIn('checked',a)
        self.assertIn('policy-offer',p.ids);self.assertIn('policy-consent',p.ids)
        self.assertNotIn(OFFER.decode(),text);self.assertNotIn(CONSENT.decode(),text)
    def test_default_pages_disabled_without_policy_or_extra_asset(self):
        p,_=self.page('/account');self.assertEqual(p.meta['court-registration-mode'],'disabled');self.assertIn('disabled',p.ids['register'][1]);self.assertNotIn('registration-policy',p.ids)
        self.assertEqual(p.scripts,['/static/account_cabinet.js'])
        p,_=self.page('/account/verify');self.assertEqual(p.meta['court-registration-mode'],'disabled');self.assertNotIn('registration-policy',p.ids)
        self.assertEqual(self.sent,[])
    def test_ordinary_pages_two_unchecked_choices_static_text_only(self):
        self.enable();before=self.db.total_changes
        p,t=self.page('/account');self.assertEqual(p.meta['court-registration-mode'],'ordinary');self.assert_panel(p,t)
        self.assertEqual(p.scripts,['/static/account_challenge.js','/static/account_cabinet.js'])
        p,t=self.page('/account/verify');self.assertEqual(p.meta['court-registration-mode'],'ordinary');self.assert_panel(p,t);self.assertIn('disabled',p.ids['submit'][1]);self.assertEqual(p.scripts,['/static/account_challenge.js'])
        self.assertEqual(self.db.total_changes,before);self.assertEqual(self.sent,[])
    def test_owner_stage_invite_marker_and_reset_unchanged(self):
        self.service.configure_owner_enrollment();self.app.config.update(COURTMON_ACCOUNT_STAGE='read-only',COURTMON_ACCOUNT_STAGE_MAIL=True,COURTMON_OWNER_ENROLLMENT_AVAILABLE=lambda: True)
        p,_=self.page('/account');self.assertEqual(p.meta['court-registration-mode'],'owner');self.assertEqual(p.meta['court-registration'],'enabled');self.assertNotIn('disabled',p.ids['register'][1]);self.assertNotIn('registration-policy',p.ids)
        p,_=self.page('/account/verify');self.assertEqual(p.meta['court-registration-mode'],'owner');self.assertNotIn('registration-policy',p.ids);self.assertNotIn('disabled',p.ids['submit'][1])
        p,_=self.page('/account/reset');self.assertEqual(p.meta['court-registration-mode'],'reset');self.assertNotIn('registration-policy',p.ids);self.assertNotIn('disabled',p.ids['submit'][1])
        self.app.config['COURTMON_OWNER_ENROLLMENT_AVAILABLE']=lambda: False
        p,_=self.page('/account');self.assertIn('disabled',p.ids['register'][1]);self.assertEqual(self.sent,[])
    def test_read_only_page_never_promoted_by_ordinary_configuration(self):
        self.enable();self.app.config.update(COURTMON_ACCOUNT_STAGE='read-only',COURTMON_ACCOUNT_STAGE_MAIL=True)
        p,_=self.page('/account');self.assertEqual(p.meta['court-registration-mode'],'owner');self.assertIn('disabled',p.ids['register'][1]);self.assertNotIn('registration-policy',p.ids)
    def test_preview_exception_display_closed(self):
        def fail():raise ValueError('fixture failure')
        self.service.registration_policy_preview=fail
        p,_=self.page('/account');self.assertEqual(p.meta['court-registration-mode'],'disabled');self.assertIn('disabled',p.ids['register'][1]);self.assertNotIn('registration-policy',p.ids)

if __name__=='__main__':unittest.main()
