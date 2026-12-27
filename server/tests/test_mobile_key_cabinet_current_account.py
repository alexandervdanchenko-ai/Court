"""Canonical Accounts/Storage acceptance for disabled/expanded cabinet schema.
All keys/account addresses and payment records are fictional isolated test fixtures.
"""
import base64
import hashlib
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from admincenter import mobile_key_authority as M, mobile_cabinet_wire as C
from test_mobile_key_current_owner import env, register, pair, NOW, EMAIL, ORDINARY, PASSWORD, IP, PHONE, PC_A, PC_B

NONCE=base64.urlsafe_b64encode(b"c"*16).decode().rstrip("=")
STATUS_ID="fixture-status"
CABINET_ID="fixture-cabinet"

@pytest.mark.parametrize("owner,email,kind,cap",[
    (False,ORDINARY,"trial",NOW+7*86400),
    (True,EMAIL,"complimentary",NOW+900),
])
def test_account_storage_pair_migration_and_rollback(env,owner,email,kind,cap):
    _,svc,clock=env
    web=register(svc,email,owner=owner)
    old=M.MobileKeyAuthority(svc,enabled=True)
    paired,phone_key=pair(old,web)
    raw=paired["token"]
    status_key=Ed25519PrivateKey.generate()
    cabinet_key=Ed25519PrivateKey.generate()
    cfg=M.CabinetSigningAuthority(STATUS_ID,status_key.public_key().public_bytes_raw(),
      CABINET_ID,cabinet_key.public_key().public_bytes_raw(),cabinet_key.sign)
    before=old.request_challenge(raw,PHONE,"status",M.status_payload(NONCE,STATUS_ID))
    enabled=M.MobileKeyAuthority(svc,enabled=True,cabinet_enabled=True,cabinet_signing=cfg)
    assert enabled.issue_status(raw,PHONE,before["nonce"],phone_key.sign(before["transcript"]),NONCE,
        key_id=STATUS_ID,signer=status_key.sign)["payload"]["access_until"]==NOW+60
    if owner:
        pc,_=svc.login(email,PASSWORD,IP,kind="desktop",install_id=PC_A);assert pc
        moved,_=svc.login(email,PASSWORD,IP,kind="desktop",install_id=PC_B,transfer=True);assert moved
    req=enabled.request_challenge(raw,PHONE,"cabinet",M.cabinet_payload(NONCE,CABINET_ID))
    result=enabled.issue_cabinet(raw,PHONE,req["nonce"],phone_key.sign(req["transcript"]),NONCE)
    expected=C.CabinetRequest(CABINET_ID,PHONE,hashlib.sha256(
        b"courtmon-phone-cabinet-grant/1\0"+raw.encode()).hexdigest(),NONCE,email)
    view=C.verify_cabinet_wire(M.canonical(result),expected,now=NOW,pinned_key=cabinet_key.public_key())
    assert view.kind==kind and view.access_until==min(cap,paired["expires_at"])
    assert view.display_until==NOW+60
    disabled=M.MobileKeyAuthority(svc,enabled=True)
    with pytest.raises(M.Unavailable):
        disabled.request_challenge(raw,PHONE,"cabinet",M.cabinet_payload(NONCE,CABINET_ID))
    req=disabled.request_challenge(raw,PHONE,"status",M.status_payload(NONCE,STATUS_ID))
    assert disabled.issue_status(raw,PHONE,req["nonce"],phone_key.sign(req["transcript"]),NONCE,
        key_id=STATUS_ID,signer=status_key.sign)["payload"]["access_until"]==NOW+60
    logout=disabled.request_challenge(raw,PHONE,"logout",b"")
    disabled.logout_phone(raw,PHONE,logout["nonce"],phone_key.sign(logout["transcript"]))
    assert svc.db.execute("SELECT COUNT(*) FROM mobile_key_sessions").fetchone()[0]==0
