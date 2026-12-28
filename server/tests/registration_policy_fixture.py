"""Explicit fictional consent fixture, never imported by application code."""
import hashlib
from admincenter.registration_acceptance import Policy
OFFER=b'fictional fixture offer'; CONSENT=b'fictional fixture consent'
POLICY=Policy(True,'fixture-offer-v1',hashlib.sha256(OFFER).hexdigest(),'fixture-consent-v1',hashlib.sha256(CONSENT).hexdigest())
ACCEPTANCE={k:{'accepted':True,'version':getattr(POLICY,k+'_version'),'sha256':getattr(POLICY,k+'_sha256')} for k in ('offer','consent')}
def enable(service):
    service.configure_ordinary_registration(POLICY,offer_bytes=OFFER,consent_bytes=CONSENT)
