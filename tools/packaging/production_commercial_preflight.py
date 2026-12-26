"""Offline shape and trust-pin admission for a future commercial release.

Nothing here establishes actual operator approval, domain ownership, live TLS,
signature provenance, installation/update/rollback acceptance, or publication.
Callers must supply the independently reviewed HTTPS origins and DER SHA256
public-key pins. No files, environment, key generation, signing or network.
This separate gate is not used by the synthetic builder.
"""
from dataclasses import dataclass
import hashlib
import hmac
import re

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from courtmon.build_config import DEV_SERVER_PUBLIC_KEY_PEM
from courtmon.signed_updates import origin as signed_origin

_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_TLD = re.compile(r"[a-z]{2,63}")
_SEGMENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}")
_PIN = re.compile(r"[0-9a-f]{64}")
_RESERVED = frozenset(("invalid", "test", "example", "local", "localhost",
                       "localdomain", "internal", "lan", "home", "corp", "arpa", "onion"))
_EXAMPLE = ("example.com", "example.net", "example.org")


@dataclass(frozen=True)
class ValidatedProductionInputs:
    """Validated shape only. Never an authorization or release-ready result."""
    license_origin: str
    update_manifest_url: str
    package_url: str
    license_public_pem: bytes
    update_public_pem: bytes
    license_public_sha256: str
    update_public_sha256: str
    build: int


def _origin(value):
    # One spelling only: lower-case ASCII DNS, implicit standard HTTPS port,
    # no credentials, slash, query, IP literal, or confusable normalization.
    if type(value) is not str or not value.startswith("https://"):
        raise ValueError("reviewed canonical HTTPS origin required")
    host = value[len("https://"):]
    labels = host.split(".")
    if (len(host) > 253 or len(labels) < 2
            or any(not _LABEL.fullmatch(label) for label in labels)
            or not _TLD.fullmatch(labels[-1]) or labels[-1] in _RESERVED
            or any(host == d or host.endswith("." + d) for d in _EXAMPLE)):
        raise ValueError("reviewed canonical HTTPS origin required")
    return value


def _asset(value, reviewed_origin, suffix):
    if (type(value) is not str or len(value) > 2048
            or not value.startswith(reviewed_origin + "/")):
        raise ValueError("asset must use reviewed update origin")
    path = value[len(reviewed_origin)+1:]
    if (not path.endswith(suffix)
            or any(not _SEGMENT.fullmatch(seg) for seg in path.split("/"))):
        raise ValueError("canonical fixed asset path required")
    # Keep the existing runtime origin parser as an independent agreement check.
    if signed_origin(value) != (reviewed_origin[len("https://"):], 443):
        raise ValueError("runtime update origin mismatch")
    return value


def _public_key(pem, pin):
    if type(pem) is not bytes or not 1 <= len(pem) <= 1024:
        raise ValueError("public PEM required")
    if type(pin) is not str or not _PIN.fullmatch(pin):
        raise ValueError("independently reviewed DER SHA256 pin required")
    try:
        key = serialization.load_pem_public_key(pem)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError()
        canonical = key.public_bytes(serialization.Encoding.PEM,
                                     serialization.PublicFormat.SubjectPublicKeyInfo)
        der = key.public_bytes(serialization.Encoding.DER,
                               serialization.PublicFormat.SubjectPublicKeyInfo)
    except (ValueError, TypeError):
        raise ValueError("Ed25519 public PEM required") from None
    if pem.replace(b"\r\n", b"\n") != canonical:
        raise ValueError("single canonical public PEM required")
    if canonical == DEV_SERVER_PUBLIC_KEY_PEM:
        raise ValueError("development public key is forbidden")
    digest = hashlib.sha256(der).hexdigest()
    if not hmac.compare_digest(digest, pin):
        raise ValueError("public key does not match reviewed pin")
    return canonical, digest


def validate_production_inputs(*, commercial, personal_mobile_experiment, build,
                               license_origin, reviewed_license_origin,
                               update_manifest_url, package_url, reviewed_update_origin,
                               license_public_pem, update_public_pem,
                               reviewed_license_public_sha256,
                               reviewed_update_public_sha256):
    """Validate supplied reviewed inputs; no result proves actual deployment."""
    if commercial is not True or personal_mobile_experiment is not False:
        raise ValueError("non-experimental commercial build required")
    if type(build) is not int or not 1 <= build <= 65535:
        raise ValueError("Windows build number out of range")
    lic = _origin(license_origin)
    if lic != _origin(reviewed_license_origin):
        raise ValueError("license origin differs from review")
    update = _origin(reviewed_update_origin)
    manifest = _asset(update_manifest_url, update, ".json")
    package = _asset(package_url, update, ".zip")
    lkey, lpin = _public_key(license_public_pem, reviewed_license_public_sha256)
    ukey, upin = _public_key(update_public_pem, reviewed_update_public_sha256)
    if lkey == ukey or lpin == upin:
        raise ValueError("license and offline update keys must be distinct")
    return ValidatedProductionInputs(lic, manifest, package, lkey, ukey,
                                     lpin, upin, build)
