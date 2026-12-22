"""Source-contract для iOS-части server-worker; это не замена Swift build/XCTest или приёмке на устройстве."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def test_core_heartbeat_preserves_legacy_defaults_and_supports_phone_role():
    source = read("ios/CourtCore/Sources/CourtCore/Relay.swift")
    assert 'installID: String? = nil' in source
    assert 'device: String? = nil' in source
    assert 'role: RelayHeartbeatRole? = nil' in source
    for field in ('payload["install_id"]', 'payload["device"]', 'payload["role_nonce"]',
                  'payload["role_primary"]', 'payload["role_backup"]', 'payload["role_host"]'):
        assert field in source
    tests = read("ios/CourtCore/Tests/CourtCoreTests/RelayTests.swift")
    assert "testPhonePrimaryHeartbeatCarriesVerifiedRoleIdentity" in tests
    assert "testNonPrimaryPhoneDoesNotClaimRoleHost" in tests


def test_ios_verifies_signed_role_with_license_key_and_rejects_invalid_response():
    license_source = read("ios/CourtMobile/Sources/License.swift")
    relay_source = read("ios/CourtMobile/Sources/RelayChannel.swift")
    assert "struct RoleInfo" in license_source
    assert 'payload["format"] as? String == "courtmon-role/1"' in license_source
    assert "License.verifiedPayload(blob: blob)" in license_source
    assert "roleFirm == expectedFirm" in license_source
    assert "RoleInfo.verify(blob: roleBlob, firmID: info.firmID)" in relay_source
    assert "throw RelayError.invalidLicense" in relay_source
    assert 'var role: String?' in relay_source
    assert 'installID: installID, device: "phone"' in relay_source
    assert "role?.heartbeat(installID: installID)" in relay_source


def test_store_persists_verified_role_and_throttles_heartbeat_without_data_loss():
    source = read("ios/CourtMobile/Sources/Store.swift")
    assert 'defaults.string(forKey: "relay.role")' in source
    assert "RoleInfo.verify(blob: roleBlob, firmID: saved.firmID)" in source
    assert 'defaults.set(blob, forKey: "relay.role")' in source
    assert source.count('defaults.removeObject(forKey: "relay.role")') >= 3
    assert source.count('defaults.removeObject(forKey: "relay.heartbeat_at")') >= 2
    assert "timeIntervalSince(lastHeartbeat) >= 300" in source
    assert "try await relayClient.heartbeat(role: info.role)" in source
    assert "acceptPhoneLicense(activatedLicense, heartbeatSent: true)" in source
    # Блокирующие ошибки по-прежнему не обходятся другим каналом.
    assert "case .unauthorized, .accessDenied, .licenseLocked: return true" in source


def test_python_worker_uses_existing_transport_and_strict_provenance():
    source = read("courtmon/server_worker.py")
    assert "relay_sync.run_once" in source
    assert "mobile.run_command" in source
    assert "mobile.publish" in source
    assert "JOIN relay_command_dedup" in source
    assert "d.author_node=?" in source
    assert 'node.get("device") != "phone"' in source
    assert 'node.get("role_nonce") != payload["nonce"]' in source
    assert 'payload.get("worker") != self.install_id' in source
    assert "BEGIN IMMEDIATE" in source
    assert "server_worker_jobs" in source
    assert "--activation-key-file" in source and "--firm-key-file" in source
