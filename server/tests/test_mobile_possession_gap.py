"""Characterize the dormant phone POSSESSION gap, not release acceptance.

Do not turn these tests into an HTTP adapter. The current credential authority
does not authenticate a device-held key. All credentials here are ephemeral
fixtures; no actual phone, account, route deployment, or outbound request.
"""
import base64
import inspect
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from admincenter.mobile_authority import MobileAuthority, Unavailable
from admincenter.mobile_status import issue_mobile_status
from admincenter.keys import canonical
from test_mobile_reader_authority_boundary import env, register, pair, PHONE
from test_mobile_authority import env as app_env


def test_dormant_pair_offer_carries_no_device_key_proof(env):
    accounts,mobile,_,_=env
    web=register(accounts)
    offer=mobile.begin_pair(web,PHONE,consent=True)
    # A caller holding the copied offer and the same public device identifier
    # can consume it without any device key or proof argument. There is no
    # way for this API to distinguish that caller from the intended phone.
    copied_offer=str(offer["pairing_token"]);copied_device=str(PHONE)
    issued=mobile.complete_pair(copied_offer,copied_device)
    assert mobile.authorize(issued["token"],PHONE)
    with pytest.raises(Unavailable):
        mobile.complete_pair(offer["pairing_token"],PHONE)
    assert set(inspect.signature(mobile.complete_pair).parameters)=={"pairing_token","device_id"}
    fields={r["name"] for r in accounts.db.execute("PRAGMA table_info(mobile_authority_sessions)")}
    assert fields=={"account_id","token_hash","device_id","expires_at"}


def test_dormant_copied_bearer_and_device_id_can_obtain_status(env):
    accounts,mobile,_,clock=env
    raw,_=pair(mobile,register(accounts),PHONE)
    # Two synthetic caller contexts are indistinguishable to bearer+ID auth.
    assert mobile.authorize(raw,PHONE)==mobile.authorize(str(raw),str(PHONE))
    key=Ed25519PrivateKey.generate()
    for fixture_nonce in (b"a"*16,b"b"*16):
        nonce=base64.urlsafe_b64encode(fixture_nonce).decode().rstrip("=")
        value=issue_mobile_status(mobile,str(raw),str(PHONE),nonce,key_id="fixture",signer=key.sign)
        key.public_key().verify(base64.b64decode(value["sig"]),canonical(value["payload"]))
        assert value["payload"]["nonce"]==nonce
        assert value["payload"]["checked_at"]==clock[0]
    # The status is a signed response, not device possession or a data grant.
    assert set(inspect.signature(mobile.authorize_locked).parameters)=={"raw","device_id"}


def test_production_app_has_no_independent_mobile_registration(app_env):
    app,_,accounts,_,_=app_env
    paths={rule.rule for rule in app.url_map.iter_rules()}
    assert not any(p.startswith(("/api/account/mobile","/api/mobile","/_lab/")) for p in paths)
    assert not app.config["PERSONAL_RELAY_ENABLED"]
    assert accounts.db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name LIKE 'mobile_authority_%'").fetchone()[0]==0
    with pytest.raises(Unavailable):MobileAuthority(accounts)
