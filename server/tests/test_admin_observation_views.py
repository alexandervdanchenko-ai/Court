import base64, unittest
from test_commercial_startup import RouteTests, ORIGIN
from admincenter.staff_mfa import totp_for
from admincenter.admin_observation_views import ProductProjection,InfraReadPrincipal,infra_panel,product_release_panel
class AdminObservationTests(unittest.TestCase):
    setUp=RouteTests.setUp
    app=RouteTests.app
    def _login(self,app,role):
        staff=app.config['STAFF'];password='synthetic-staff-password-123';email=role+'@example.invalid'
        seed=staff.create_staff(email,password,role);raw=base64.b32decode(seed+'='*((-len(seed))%8))
        c=app.test_client();r=c.post('/api/staff/login',json=dict(email=email,password=password,otp=totp_for(raw,staff.now()//30)),base_url=ORIGIN,headers={'Origin':ORIGIN})
        self.assertEqual(r.status_code,200);return c
    def test_existing_staff_page_scopes(self):
        app=self.app(staff=True);owner=self._login(app,'owner');support=self._login(app,'support');anon=app.test_client()
        marker=b'id="release-observations"'
        def page(c):return c.get('/staff',base_url=ORIGIN)
        self.assertNotIn(marker,page(owner).data)
        now=app.config['STAFF'].now();k=dict(platform='windows',architecture='x64',channel='stable')
        app.config['COURTMON_PRODUCT_RELEASE_PROJECTION']=ProductProjection(now,(dict(k,version='b65217'),),(),())
        self.assertNotIn(marker,page(anon).data);self.assertNotIn(marker,page(support).data)
        r=page(owner);self.assertIn(marker,r.data);self.assertIn(b'b65217',r.data);self.assertEqual(r.headers['Cache-Control'],'no-store')
        self.assertEqual(owner.get('/infra',base_url=ORIGIN).status_code,404)
        self.assertEqual(owner.post('/api/staff/accounts/1/license',json={},base_url=ORIGIN).status_code,404)
        self.assertEqual(owner.post('/api/account/checkout',json={},base_url=ORIGIN).status_code,404)
    def test_staff_off_even_with_projection(self):
        app=self.app(staff=False);app.config['COURTMON_PRODUCT_RELEASE_PROJECTION']=ProductProjection(0,(),(),())
        self.assertEqual(app.test_client().get('/staff',base_url=ORIGIN).status_code,404)
    def test_stale_and_invalid_projection_not_rendered_as_data(self):
        now=1000;owner={'role':'owner'}
        self.assertIsNone(product_release_panel(owner,stage='disabled',projection=ProductProjection(now,(),(),()),now=now))
        self.assertFalse(product_release_panel(owner,stage='read-only',projection=ProductProjection(now-301,(),(),()),now=now)['available'])
        self.assertFalse(product_release_panel(owner,stage='read-only',projection=ProductProjection(now,({'email':'fixture@example.invalid'},),(),()),now=now)['available'])
    def test_infrastructure_no_inherited_role_or_collection(self):
        class Fake:
            calls=0
            def snapshot(self):self.calls+=1;return None
        a=Fake();now=1000
        for principal in (None,{'role':'owner'},InfraReadPrincipal('product','read',True),InfraReadPrincipal('infrastructure','read',False),InfraReadPrincipal('infrastructure','write',True)):
            self.assertIsNone(infra_panel(principal,enabled=True,adapter=a,now=now))
        good=InfraReadPrincipal('infrastructure','read',True)
        self.assertIsNone(infra_panel(good,enabled=False,adapter=a,now=now));self.assertEqual(a.calls,0)
        self.assertIn('Данные недоступны',infra_panel(good,enabled=True,adapter=a,now=now));self.assertEqual(a.calls,1)
if __name__=="__main__":unittest.main()
