"""Read-only synthetic two-build update pair validation; not an installation gate.

Both bundles must already have been built and individually checked by the
synthetic commercial build helper. This validates their shared test-only trust
and signed archive bytes before a disposable VM attempt. It never loads a
private key, starts a process, contacts a server, or touches installation roots.
"""
from dataclasses import dataclass
import hashlib
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from courtmon import signed_updates as signed

SYNTHETIC_ISSUER = "https://license.example.invalid"
SYNTHETIC_UPDATE = "https://updates.example.invalid/latest.json"


@dataclass(frozen=True)
class SyntheticBundle:
    build: int
    version: str
    license_public: bytes
    update_public: bytes
    license_server: str
    update_manifest_url: str
    manifest: bytes
    package: Path
    exe: Path | None = None


def _canonical_public(data):
    key = serialization.load_pem_public_key(data)
    if not isinstance(key, Ed25519PublicKey):
        raise ValueError("Synthetic pair requires Ed25519 public keys")
    canonical = key.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    if canonical != data:
        raise ValueError("Noncanonical synthetic public key")
    return canonical


def _asset(path, expected):
    from tools.packaging.synthetic_commercial_build import assert_no_reparse
    path = Path(path)
    assert_no_reparse(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_size != expected["size"]:
        raise ValueError("Synthetic pair asset size/path mismatch")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected["sha256"]:
        raise ValueError("Synthetic pair asset digest mismatch")


def validate_pair(base: SyntheticBundle, successor: SyntheticBundle, *, now):
    """Return evidence only after both signed bundles match one test-only key."""
    if type(base.build) is not int or type(successor.build) is not int or not (1 <= base.build < successor.build <= 65535):
        raise ValueError("Synthetic Windows build numbers must be increasing and distinct")
    from courtmon.build_config import DEV_SERVER_PUBLIC_KEY_PEM
    for bundle in (base, successor):
        if bundle.license_server != SYNTHETIC_ISSUER or bundle.update_manifest_url != SYNTHETIC_UPDATE:
            raise ValueError("Synthetic pair requires fixed invalid endpoints")
        lic = _canonical_public(bundle.license_public)
        upd = _canonical_public(bundle.update_public)
        if lic == upd or lic == DEV_SERVER_PUBLIC_KEY_PEM or upd == DEV_SERVER_PUBLIC_KEY_PEM:
            raise ValueError("Synthetic pair needs distinct ephemeral public keys")
    if base.license_public != successor.license_public or base.update_public != successor.update_public:
        raise ValueError("Synthetic pair key changed between builds")
    payloads = []
    for bundle, current in ((base, 0), (successor, base.build)):
        payload = signed.verify_manifest(bundle.manifest, base.update_public, SYNTHETIC_UPDATE, current, now=now)
        if payload["build"] != bundle.build or payload["version"] != bundle.version:
            raise ValueError("Signed synthetic pair version/build differs from evidence")
        _asset(bundle.package, payload["assets"]["package"])
        if payload["format"] == signed.FORMAT:
            if bundle.exe is None:
                raise ValueError("Legacy synthetic pair requires EXE evidence")
            _asset(bundle.exe, payload["assets"]["exe"])
        elif bundle.exe is not None:
            raise ValueError("ZIP-only pair must not require a separate EXE")
        payloads.append(payload)
    if payloads[0]["format"] != payloads[1]["format"]:
        raise ValueError("Mixed synthetic manifest formats require separate parser compatibility evidence")
    if payloads[0]["assets"]["package"]["sha256"] == payloads[1]["assets"]["package"]["sha256"]:
        raise ValueError("Synthetic pair archives must be genuinely distinct")
    if (payloads[0]["format"] == signed.FORMAT and
            payloads[0]["assets"]["exe"]["sha256"] == payloads[1]["assets"]["exe"]["sha256"]):
        raise ValueError("Synthetic pair EXEs must be genuinely distinct")
    return {
        "base": f"{base.version}-b{base.build}",
        "successor": f"{successor.version}-b{successor.build}",
        "manifest_sha256": [hashlib.sha256(b.manifest).hexdigest() for b in (base, successor)],
        "manifest_format": payloads[0]["format"],
        "update_public_sha256": hashlib.sha256(base.update_public).hexdigest(),
        "synthetic_only": True,
        "installed_or_launched": False,
        "native_install_acceptance": False,
    }
