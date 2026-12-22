"""Воспроизводимо генерирует только dev-fixtures для общей проверки подписи Python/Android."""
import base64
import json
from pathlib import Path

from cryptography.hazmat.primitives import serialization

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "tests" / "fixtures" / "signed_access"
PRIVATE_KEY = ROOT / "server" / "keys" / "dev_ed25519_private.pem"
NOW = "2026-12-23 12:00:00"
INSTALL_ID = "00000000-0000-4000-8000-000000000001"
BACKUP_1 = "00000000-0000-4000-8000-000000000002"
BACKUP_2 = "00000000-0000-4000-8000-000000000003"
WORKER = "00000000-0000-4000-8000-000000000004"


def canonical(payload):
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sign(key, payload):
    envelope = {"payload": payload, "sig": base64.b64encode(key.sign(canonical(payload))).decode("ascii")}
    return json.dumps(envelope, ensure_ascii=False, separators=(",", ":")) + "\n"


def license_payload(paid_until="2027-01-22 12:00:00", status="active", lock_mode="hard"):
    return {
        "format": "courtmon-license/1",
        "firm": "ООО Ромашка",
        "firm_id": 7,
        "install_id": INSTALL_ID,
        "tariff": {"blocks": ["civil", "writs"], "seats": 3},
        "paid_until": paid_until,
        "status": status,
        "lock_mode": lock_mode,
        "issued_at": NOW,
        "nonce": "android-signed-access-fixture",
    }


def role_payload(firm_id=7, backup=None):
    return {
        "format": "courtmon-role/1",
        "firm_id": firm_id,
        "primary": INSTALL_ID,
        "backup": list(backup if backup is not None else [BACKUP_1, BACKUP_2]),
        "worker": WORKER,
        "nonce": "role-android-fixture-1",
        "issued_at": NOW,
        "expires": "2026-12-30 12:00:00",
    }


def main():
    key = serialization.load_pem_private_key(PRIVATE_KEY.read_bytes(), password=None)
    documents = {
        "license_active.json": license_payload(),
        "license_soft_expired.json": license_payload("2026-12-17 12:00:00", lock_mode="soft"),
        "license_hard_expired.json": license_payload("2026-12-17 12:00:00", lock_mode="hard"),
        "license_blocked.json": license_payload(status="blocked"),
        "role.json": role_payload(),
        "role_other_firm.json": role_payload(firm_id=8),
        "role_duplicate.json": role_payload(backup=[BACKUP_1, BACKUP_1]),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    for name, payload in documents.items():
        (OUT / name).write_text(sign(key, payload), encoding="utf-8", newline="\n")
    manifest = {
        "now": NOW,
        "install_id": INSTALL_ID,
        "documents": {name: payload for name, payload in documents.items()},
    }
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Generated {len(documents)} signed dev fixtures in {OUT}")


if __name__ == "__main__":
    main()
