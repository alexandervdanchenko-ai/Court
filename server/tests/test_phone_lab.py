"""Synthetic owner -> offer -> phone -> signed wire -> foreground verification."""
import json

import pytest

from admincenter.mobile_authority import Unavailable, PAIR_TTL
from phone_lab import PhoneLab, Phone
from test_mobile_reader_authority_boundary import (
    register, login, PHONE, OTHER, NOW, PC_A, PC_B,
)


@pytest.fixture
def lab():
    clock = [NOW]
    service = PhoneLab(lambda: clock[0], enabled=True)
    try:
        web = register(service.accounts)
        offer = service.authority.begin_pair(web, PHONE, consent=True)["pairing_token"]
        yield service, web, offer, clock
    finally:
        service.store.close_current()


def test_explicit_opt_in_only():
    for kwargs in ({}, {"enabled": False}, {"enabled": 1}, {"enabled": "true"}):
        with pytest.raises(Unavailable):
            PhoneLab(lambda: NOW, **kwargs)


def test_confirmed_pc_transfer_preserves_phone(lab):
    service, web, offer, clock = lab
    login(service.accounts, kind="desktop", install=PC_A)
    with pytest.raises(Unavailable):
        service.enroll(offer, OTHER)
    phone = service.enroll(offer, PHONE)
    with pytest.raises(Unavailable):
        service.enroll(offer, PHONE)
    assert phone.refresh(service).access_until == NOW + 60
    login(service.accounts, kind="desktop", install=PC_B, transfer=True)
    clock[0] += 5
    assert phone.refresh(service).checked_at == NOW + 5
    service.authority.revoke_phone(web, consent=True)
    with pytest.raises(Unavailable):
        phone.refresh(service)


def test_expired_pair(lab):
    service, _, offer, clock = lab
    clock[0] += PAIR_TTL
    with pytest.raises(Unavailable):
        service.enroll(offer, PHONE)


def test_other_owner_same_device_and_replacement(lab):
    service, web, offer, _ = lab
    first = service.enroll(offer, PHONE)
    other = register(service.accounts, "other@example.invalid")
    second = service.enroll(service.authority.begin_pair(other, PHONE, consent=True)["pairing_token"], PHONE)
    generation, _ = first.request(service)
    # Even a valid signature for the same device AND challenge belongs to the other token.
    wire = service.respond(second._raw, PHONE, generation)
    with pytest.raises(Unavailable):
        first.receive(generation, wire, NOW)
    service.authority.revoke_phone(other, consent=True)
    with pytest.raises(Unavailable):
        second.refresh(service)
    assert first.refresh(service).checked_at == NOW
    new = service.authority.begin_pair(web, OTHER, consent=True, replace=True)
    replacement = service.enroll(new["pairing_token"], OTHER)
    with pytest.raises(Unavailable):
        first.refresh(service)
    assert replacement.refresh(service).checked_at == NOW


def test_replay_cancel_stale_and_expiry(lab):
    service, _, offer, clock = lab
    phone = service.enroll(offer, PHONE)
    old = phone.request(service)
    current = phone.request(service)
    with pytest.raises(Unavailable):
        phone.receive(*old, NOW)
    assert phone.receive(*current, NOW).access_until == NOW + 60
    with pytest.raises(Unavailable):
        phone.receive(*current, NOW)
    cancelled = phone.request(service)
    phone.cancel()
    with pytest.raises(Unavailable):
        phone.receive(*cancelled, NOW)
    delayed = phone.request(service)
    clock[0] += 60
    with pytest.raises(Unavailable):
        phone.receive(*delayed, clock[0])


def test_strict_wire_and_signature(lab):
    service, _, offer, _ = lab
    phone = service.enroll(offer, PHONE)
    for mutate in (
        lambda b: b'{"sig":"bad",' + b[1:],
        lambda b: b.replace(b'"v":1', b'"v":0,"v":1'),
        lambda b: b.replace(b'"v":1', b'"v":NaN'),
        lambda b: b + b" " * 1024,
        lambda b: b"\xff", lambda b: b"[]", lambda b: b[:-1],
        lambda b: b.replace(str(NOW + 60).encode(), str(NOW + 59).encode()),
    ):
        tag, wire = phone.request(service)
        assert phone._raw.encode() not in wire
        with pytest.raises(Unavailable):
            phone.receive(tag, mutate(wire), NOW)
        with pytest.raises(Unavailable):
            phone.receive(tag, wire, NOW)


def test_wrong_family_device_key_and_recipient(lab):
    service, _, offer, _ = lab
    phone = service.enroll(offer, PHONE)
    for raw, device in (("ps1_" + "Z"*43, PHONE), (offer, PHONE), (phone._raw, OTHER)):
        with pytest.raises(Unavailable):
            Phone(raw, device, phone._public).refresh(service)
    foreign = PhoneLab(lambda: NOW, enabled=True)
    try:
        with pytest.raises(Unavailable):
            Phone(phone._raw, PHONE, foreign._key.public_key()).refresh(service)
    finally:
        foreign.store.close_current()
    nonce, wire = phone.request(service)
    assert json.loads(wire)["payload"]["nonce"] == nonce
    with pytest.raises(Unavailable):
        phone.receive(nonce, wire, NOW - 1)


def test_failed_refresh_after_revoke_invalidates_inflight_reply(lab):
    service, web, offer, _ = lab
    phone = service.enroll(offer, PHONE)
    pending = phone.request(service)
    service.authority.revoke_phone(web, consent=True)
    with pytest.raises(Unavailable):
        phone.refresh(service)
    with pytest.raises(Unavailable):
        phone.receive(*pending, NOW)


def test_wrong_signed_nonce_even_with_current_callback(lab):
    service, _, offer, _ = lab
    phone = service.enroll(offer, PHONE)
    _, stale = phone.request(service)
    current, _ = phone.request(service)
    with pytest.raises(Unavailable):
        phone.receive(current, stale, NOW)
