"""Metadata contract only; no provider, secrets, database or production access."""
import hashlib,unittest
from admincenter import pilot_deployment_contract as P
import test_tochka_production_readiness as T

class PilotConfigTests(unittest.TestCase):
    now=1800000000
    offer=b"synthetic license terms"; consent=b"synthetic separate consent"
    def manifest(self):
        return dict(mode="closed_single_buyer",enabled=False,product="nonexclusive_software_license_30d",
            registration_ref="registration-review",payment_ref="payment-review",buyer_digest="a"*64,
            invitation_expires_at=self.now+3600,offer_version="offer-v1",offer_sha256=hashlib.sha256(self.offer).hexdigest(),
            consent_version="consent-v1",consent_sha256=hashlib.sha256(self.consent).hexdigest(),
            amount_minor=200000,period_days=30,currency="RUB",payment_mode="manual_sbp",auto_renew=False,
            auto_refund=False,receipt_delivery="bank",phase="invite",approved_order_id=None,
            approved_request_digest=None,dispatch_expires_at=None,provider_metadata=None,fiscal_review_ref=None)
    def inspect(self,m,**kwargs):
        return P.inspect_intent(m,manifest_sha256=kwargs.pop("manifest_sha256",P.canonical_digest(m)),
            offer_bytes=kwargs.pop("offer_bytes",self.offer),consent_bytes=self.consent,now=self.now,**kwargs)
    def order(self):
        m=self.manifest(); p=T.ReadinessTests().config(); p.update(terms_version=m["offer_version"],terms_sha256=m["offer_sha256"],
            approval_ref=m["payment_ref"],payment_link_origins=["https://not-configured-pay.courtmonitor.ru"])
        m.update(phase="order",approved_order_id="order-"+"a"*32,approved_request_digest="c"*64,
            dispatch_expires_at=self.now+1200,provider_metadata=p,fiscal_review_ref="reviewed-fixture-shape")
        return m
    def test_invite_shape_only_never_activation(self):
        out=self.inspect(self.manifest()); self.assertTrue(out.intent_valid and out.registration_shape_valid)
        self.assertFalse(out.provider_shape_valid or out.activation_allowed)
        self.assertEqual(out.reason,"awaiting_verified_buyer_and_fiscal_review")
    def test_manifest_and_exact_terms_fail_closed(self):
        for change in ({"enabled":True},{"buyer_digest":"raw email"},{"invitation_expires_at":self.now},
                       {"amount_minor":1},{"auto_refund":True},{"auto_renew":True},{"receipt_delivery":"local"},
                       {"registration_ref":"payment-review"},{"jwt":"not-a-secret"}):
            m=self.manifest(); m.update(change); out=self.inspect(m)
            self.assertFalse(out.intent_valid or out.activation_allowed)
        self.assertFalse(self.inspect(self.manifest(),offer_bytes=b"modified").intent_valid)
        self.assertFalse(self.inspect(self.manifest(),manifest_sha256="f"*64).intent_valid)
    def test_invite_cannot_preapprove_order(self):
        m=self.manifest(); m["approved_order_id"]="order-"+"a"*32
        self.assertEqual(self.inspect(m).reason,"premature_payment_authority")
    def test_order_shape_is_not_license_fiscal_approval(self):
        m=self.order(); out=self.inspect(m)
        self.assertTrue(out.intent_valid and out.registration_shape_valid and out.provider_shape_valid)
        self.assertFalse(out.activation_allowed)
        self.assertEqual(out.reason,"nonexclusive_license_fiscal_mapping_unsupported")
        # Any invented rights enum or mismatched price/terms remains denied.
        for field,value in (("payment_object","rid"),("amount_minor",100),("terms_sha256","f"*64),("enabled",True)):
            bad=self.order(); bad["provider_metadata"][field]=value
            denied=self.inspect(bad); self.assertFalse(denied.intent_valid or denied.activation_allowed)
        with self.assertRaises(RuntimeError): P.compose_production_runtime(enabled=True,manifest=m)
    def test_order_scope_expiry(self):
        for change in ({"dispatch_expires_at":self.now},{"dispatch_expires_at":self.now+86401},{"approved_request_digest":"bad"},
                       {"approved_order_id":"some-other-id"},{"fiscal_review_ref":None}):
            m=self.order(); m.update(change); out=self.inspect(m)
            self.assertFalse(out.intent_valid or out.activation_allowed)

if __name__=="__main__": unittest.main()
