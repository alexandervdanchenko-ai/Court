"""Encrypted, signed exchanges over Flask's in-process WSGI client only."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from threading import Barrier

import pytest
from cryptography.exceptions import InvalidSignature

from admincenter import relay
from admincenter.keys import canonical
from admincenter.mobile_authority import Unavailable
from courtmon import sync
from shared_link_http_lab import LinkHTTP, PATH, DEVICE, PROOF, LIMIT, binding, message
from test_shared_link_sync import (
    lab, authority, desktop, register, pair, PC_A, PC_B, PHONE, OFFLINE_LEASE, A, B,
)


class Peer:
    def __init__(self, http, token, device):
        self.http = http
        self.key, self.private = http.provision(token, device)
        self.scope = binding(token, device)
        self.headers = {"Authorization": "Bearer " + token, DEVICE: device}

    def body(self, *args):
        return canonical({"nonce": self.http.challenge(self.scope, self.private.public_key()),
                          "packet": sync.seal(self.key, list(args))})

    def post(self, body, headers=None, **options):
        signature = self.private.sign(message(self.scope, body)).hex()
        fields = {**self.headers, PROOF: signature, **(headers or {})}
        options.setdefault("content_type", "application/json")
        response = self.http.client.post(PATH, data=body, headers=fields, **options)
        assert response.headers["Cache-Control"] == "no-store"
        if response.status_code != 200:
            assert not response.data
        return response

    def verify(self, body, response):
        self.http.public.verify(bytes.fromhex(response.headers[PROOF]), b"reply/1\0" + response.data)
        envelope = json.loads(response.data)
        assert set(envelope) == {"request", "packet"}
        assert envelope["request"] == sha256(message(self.scope, body)).hexdigest()
        reply = sync.unseal(self.key, envelope["packet"])
        assert set(reply) == {"result", "reply_to"}
        assert reply["reply_to"] == sha256(json.loads(body)["packet"].encode()).hexdigest()
        return reply["result"]

    def call(self, *args, status=200):
        body = self.body(*args)
        response = self.post(body)
        assert response.status_code == status
        if status == 200:
            return self.verify(body, response)


@pytest.fixture
def peers(lab):
    http = LinkHTTP(lab.service, lab.accounts.now, enabled=True)
    return Peer(http, lab.token, PC_A), Peer(http, lab.raw, PHONE)


def test_default_disabled_and_private_wsgi(lab):
    for kwargs in ({}, {"enabled": 1}, {"enabled": "true"}, {"enabled": False}):
        closed = LinkHTTP(lab.service, lab.accounts.now, **kwargs)
        assert closed.client.post(PATH).status_code == 404
        with pytest.raises(Unavailable):
            closed.provision(lab.token, PC_A)
    http = LinkHTTP(lab.service, lab.accounts.now, enabled=True)
    assert http.client.application.test_client().post(PATH).status_code == 404
    assert http.client.get(PATH).status_code == 405


def test_round_trip_replay_and_safe_retry(peers):
    pc, phone = peers
    body = pc.body("add", 0, A)
    response = pc.post(body)
    assert A.encode() not in body + response.data
    assert pc.verify(body, response) == {"accepted": 1}
    assert pc.post(body).status_code == 409
    assert pc.call("add", 0, A) == {"accepted": 1}
    assert phone.call("read") == {"revision": 1, "links": [A]}
    phone.call("add", 0, B, status=409)
    phone.call("remove", 1, A)
    pc.call("add", 2, A)
    assert phone.call("remove", 1, A) == {"accepted": 2}
    assert pc.call("read") == {"revision": 3, "links": [A]}


def test_parallel_replay_consumed_once(peers, lab):
    pc, phone = peers
    body = pc.body("add", 0, A)
    barrier = Barrier(2)

    def send(_):
        try:
            barrier.wait(timeout=5)
            return pc.post(body).status_code
        finally:
            lab.accounts.st.close_current()

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(send, range(2))) == [200, 409]
    assert phone.call("read") == {"revision": 1, "links": [A]}


def test_transfer_keeps_phone(peers, lab):
    pc, phone = peers
    pc.call("add", 0, A)
    new = desktop(lab.accounts, PC_B, transfer=True)
    assert lab.accounts.desktop_lease(new, PC_B)["state"] == "waiting_for_previous"
    with pytest.raises(Unavailable):
        Peer(pc.http, new, PC_B)
    pc.call("read", status=403)
    phone.call("add", 1, B)
    lab.accounts.desktop_release(lab.token, PC_A)
    assert lab.accounts.desktop_lease(new, PC_B)["state"] == "active"
    assert Peer(pc.http, new, PC_B).call("read") == phone.call("read")


def test_cross_account_same_device_and_wrong_scope(peers, lab):
    pc, phone = peers
    pc.call("add", 0, A)
    web = register(lab.accounts, "other@example.invalid")
    raw, _ = pair(lab.mobile, web, PHONE)
    other = Peer(pc.http, raw, PHONE)
    assert other.call("read") == {"revision": 0, "links": []}
    body = phone.body("read")
    for headers in (other.headers, pc.headers, {DEVICE: PC_B},
                    {"Authorization": "Bearer " + lab.web}, {"Authorization": "Bearer ps1_" + "Z"*43},
                    {"Authorization": ""}):
        assert phone.post(body, headers).status_code in (401, 403)
    other.call("read", {"account_id": 1}, status=400)
    assert phone.call("read")["links"] == [A]


def test_revoked_after_challenge_and_expired_lease(peers, lab):
    pc, phone = peers
    pc.call("add", 0, A)
    pending = phone.body("remove", 1, A)
    lab.mobile.revoke_phone(lab.web, consent=True)
    assert phone.post(pending).status_code == 403
    phone.call("read", status=403)
    assert pc.call("read")["links"] == [A]
    lab.clock[0] += OFFLINE_LEASE
    pc.call("add", 0, A, status=403)


def test_expired_mobile_and_subscription(peers, lab):
    pc, phone = peers
    lab.accounts.db.execute("UPDATE mobile_authority_sessions SET expires_at=?", (lab.clock[0],))
    lab.accounts.db.commit()
    phone.call("read", status=403)
    assert pc.call("read")["links"] == []
    lab.accounts.db.execute("UPDATE firms SET paid_until='2001-01-01 00:00:00'")
    lab.accounts.db.commit()
    pc.call("add", 0, A, status=403)


def test_strict_envelope_and_ciphertext(peers):
    pc, phone = peers
    body = pc.body("add", 0, A)
    obj = json.loads(body)
    for invalid in (body + b" ", b'{"nonce":"duplicate",' + body[1:], b"[]", b"\xff",
                    canonical(dict(obj, account_id=1)), canonical(dict(obj, nonce=True)),
                    canonical(dict(obj, packet={"private": "denied"}))):
        assert pc.post(invalid).status_code == 400
    assert pc.post(body, {PROOF: "0"*128}).status_code == 403
    assert pc.post(canonical(dict(obj, packet=sync.seal(phone.key, ["add", 0, A])))).status_code == 403
    assert pc.post(body).status_code == 409
    pc.call("add", 0, A, {"notes": "private"}, status=400)
    pc.call("add", 0, A + "?participant=private", status=400)
    assert phone.call("read")["revision"] == 0


def test_stale_nonce_and_response_substitution(peers, lab):
    pc, _ = peers
    old = pc.body("add", 0, A)
    current = pc.body("read")
    assert pc.post(old).status_code == 409
    lab.clock[0] += 60
    assert pc.post(current).status_code == 409
    body = pc.body("read")
    response = pc.post(body)
    with pytest.raises(AssertionError):
        pc.verify(current, response)
    response.data += b" "
    with pytest.raises(InvalidSignature):
        pc.verify(body, response)


def test_http_limits_and_browser_rejection(peers):
    pc, _ = peers
    body = pc.body("read")
    assert pc.post(body, content_type="text/plain").status_code == 415
    assert pc.post(body, {"Content-Encoding": "gzip"}).status_code == 415
    assert pc.post(body, {"Cookie": "x=y"}).status_code == 400
    assert pc.post(body, {"Origin": "https://example.invalid"}).status_code == 400
    assert pc.post(body, query_string={"owner": 1}).status_code == 400
    assert pc.post(b"x" * (LIMIT+1)).status_code == 413


def test_rate_limit_per_device(peers):
    pc, phone = peers
    for _ in range(relay.RATE_REQUESTS):
        pc.call("read")
    response = pc.post(pc.body("add", 0, A))
    assert response.status_code == 429 and int(response.headers["Retry-After"]) > 0
    assert phone.call("read")["revision"] == 0


def test_disk_failure_during_delete(peers, lab):
    pc, phone = peers
    pc.call("add", 0, A)
    lab.accounts.db.execute("""CREATE TEMP TRIGGER fail_delete BEFORE INSERT ON shared_link_changes
        WHEN NEW.removed=1 BEGIN SELECT RAISE(ABORT,'synthetic disk failure'); END""")
    phone.call("remove", 1, A, status=503)
    assert pc.call("read") == {"revision": 1, "links": [A]}
    lab.accounts.db.execute("DROP TRIGGER fail_delete")
    assert phone.call("remove", 1, A) == {"accepted": 2}


def test_storage_unavailable(peers, lab, monkeypatch):
    pc, phone = peers
    phone.call("add", 0, B)

    def unavailable():
        raise sqlite3.OperationalError("synthetic busy")

    with monkeypatch.context() as patch:
        patch.setattr(lab.mobile, "_transaction", unavailable)
        pc.call("remove", 1, B, status=503)
    assert phone.call("read") == {"revision": 1, "links": [B]}


def test_sqlite_full_leaves_previous_revision(peers, lab):
    pc, phone = peers
    db = lab.accounts.db
    pc.call("add", 0, A)
    # Force SQLite itself to report SQLITE_FULL without filling a real disk.
    db.execute("CREATE TABLE synthetic_pressure(payload BLOB)")
    pages = db.execute("PRAGMA page_count").fetchone()[0]
    db.execute(f"PRAGMA max_page_count={pages}")
    db.execute("CREATE TEMP TRIGGER pressure BEFORE INSERT ON shared_link_changes "
               "BEGIN INSERT INTO synthetic_pressure VALUES(zeroblob(524288)); END")
    with pytest.raises(sqlite3.OperationalError) as failure:
        db.execute("INSERT INTO synthetic_pressure VALUES(zeroblob(524288))")
    assert failure.value.sqlite_errorcode == sqlite3.SQLITE_FULL
    db.rollback()
    phone.call("add", 1, B, status=503)
    db.execute("DROP TRIGGER pressure")
    assert pc.call("read") == {"revision": 1, "links": [A]}
