"""Portable proof of the exact synthetic PC wire fixture; Swift remains native pending."""
import base64
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ROOT = Path(__file__).resolve().parents[1]
DRAFT = ROOT / "ios/drafts/PersonalLanWire"
FIXTURE = DRAFT / "Tests/PersonalLanWireTests/Fixtures/personal_lan_v5_synthetic.json"


def test_pc_fixture_authenticated_wire_v4_v5():
    f = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert f["synthetic"] is True
    q = {k: v[0] for k, v in parse_qs(urlsplit(f["code"]).query).items()}
    assert set(q) == {"v", "r", "n", "d", "t", "k", "fp"}
    assert q["v"] == "4" and q["r"] == "https://192.168.10.2:8799"
    assert q["t"].startswith("pq1_") and f["claim"]["token"].startswith("pl1_")
    key = base64.urlsafe_b64decode(q["k"] + "=")
    assert len(key) == 32
    for v in (4, 5):
        e = f[f"envelope{v}"]
        a = e["access"]
        assert a["access_until"] - a["checked_at"] == 60
        assert a["subscription_until"] - a["checked_at"] == 7200
        row = e["items"][0]
        b = base64.b64decode(row["blob_b64"], validate=True)
        assert hashlib.sha256(b).hexdigest() == row["sha256"]
        aad = f'courtmon-personal/3|{q["n"]}|{row["upload_id"]}'.encode()
        raw = AESGCM(key).decrypt(b[:12], b[12:], aad)
        payload = json.loads(raw)
        assert payload == f[f"plaintext{v}"] and payload["v"] == v
        assert b"PRIVATE_SENTINEL" not in raw
        assert ("details" in payload["cases"][0]) == (v == 5)
    assert f["envelope5"]["items"][0]["server_seq"] > f["envelope4"]["items"][0]["server_seq"]


def test_draft_parser_is_network_free_and_fail_closed():
    s = (DRAFT / "Sources/PersonalLanWireDraft/EphemeralLanWire.swift").read_text(encoding="utf-8")
    assert 'values["v"]=="4"' in s and 'pq1_[A-Za-z0-9_-]{43}' in s
    assert 'pl1_[A-Za-z0-9_-]{43}' in s and "guard consented" in s
    assert "privateOrigin(rawOrigin)" in s and "spkiSHA256" in s
    assert "until-checked<=60,paid-checked<=7200" in s
    assert "guard paid<=old" in s and "guard !revoked" in s
    assert "version==4 || (version==5 && publicDetails)" in s
    assert "authenticating:aad" in s and "seq>=sequence" in s
    assert "PublicCaseLink.canonical(u)==u" in s
    assert "keys.insert(key).inserted" in s
    assert "keys.isSubset(of:required.union(optional))" in s
    assert "sequence=seq;uploadID=id;hash=digest;generated=stamp;ownerUntil=paid" in s
    for forbidden in ("URLSession(", "SecTrust", "Keychain", "UserDefaults", "NSBonjourServices", "Task {"):
        assert forbidden not in s
