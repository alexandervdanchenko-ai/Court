"""Portable protocol/fixture checks; not a SwiftUI or iOS network execution."""
import base64
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from courtmon.personal_mobile import decrypt_snapshot

ROOT = Path(__file__).resolve().parents[1]
IOS = ROOT / "ios/CourtMobile/Sources"
CORE = ROOT / "ios/CourtCore/Sources/CourtCore"


def test_personal_v3_python_to_swift_fixture():
    fixture = json.loads((ROOT / "ios/CourtCore/Tests/CourtCoreTests/Fixtures/personal_v3.json").read_text())
    q = {k: v[0] for k, v in parse_qs(urlsplit(fixture["code"]).query).items()}
    assert set(q) == {"v", "r", "n", "d", "t", "k"}
    assert q["r"] == fixture["origin"] and q["v"] == "3"
    key = base64.urlsafe_b64decode(q["k"] + "=")
    item = fixture["envelope"]["items"][0]
    blob = base64.b64decode(item["blob_b64"], validate=True)
    assert hashlib.sha256(blob).hexdigest() == item["sha256"]
    assert decrypt_snapshot(key, q["n"], item["upload_id"], blob) == fixture["plaintext"]
    a = fixture["envelope"]["access"]
    assert set(a) == {"checked_at", "subscription_until", "access_until"}
    assert a["checked_at"] < a["access_until"] <= a["subscription_until"]


def test_commercial_native_target_cannot_start_legacy_store_or_payments():
    root = (IOS / "CourtMobileApp.swift").read_text()
    commercial = root.split("#if COURTMON_PERSONAL_MOBILE", 1)[1].split("#else", 1)[0]
    assert "PersonalMobileRoot()" in commercial
    assert "Store.shared" not in commercial and "PhoneMonitor.shared" not in commercial
    target = (ROOT / "ios/project.yml").read_text().split("  CourtMobileCommercial:", 1)[1].split("schemes:", 1)[0]
    assert 'COURT_PERSONAL_ORIGIN: ""' in target and "NSAllowsArbitraryLoads: false" in target
    assert "NSBonjourServices" not in target and "UIBackgroundModes" not in target
    assert "path: CourtMobile/Sources\n" not in target
    assert "CourtMobile/Sources/PersonalMobileClient.swift" in target
    assert "CourtMobile/Sources/Store.swift" not in target
    screen = (IOS / "PersonalMobileViews.swift").read_text()
    assert "subscription_until" in screen and "access_until" in screen
    for forbidden in ("Link(destination:", "StoreKit", "store.command", "PhoneMonitor", "checkout", "Оплатить", "Продлить"):
        assert forbidden not in screen


def test_personal_reader_has_only_fixed_get_and_separate_storage():
    reader = (CORE / "PersonalReader.swift").read_text()
    client = (IOS / "PersonalMobileClient.swift").read_text()
    assert 'url.path="/api/sync/snapshot"' in reader and 'r.httpMethod="GET"' in reader
    assert 'guard !data.isEmpty, data.count<=maxResponseBytes' in reader
    assert "authenticating:aad" in reader and "hash==item.sha256" in reader
    assert "item.server_seq>=p.sequence" in reader and "snapshot.generated<p.generated" in reader
    assert "completionHandler(nil)" in client and "URLSessionConfiguration.ephemeral" in client
    assert "kSecAttrAccessibleWhenUnlockedThisDeviceOnly" in client
    assert 'ru.danchenko.courtmonitor.personal-v3' in client
    assert "UserDefaults" not in client and "snapshot=nil" in client
    assert "body.count<PersonalReaderProtocol.maxResponseBytes" in client
