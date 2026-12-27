"""Offline release-intake prototype. No I/O except reading a supplied stream.

Not a publisher, endpoint, credential handler or authorization system.
The caller must supply independently approved metadata, a pinned public key,
and an immutable, privately held snapshot. Returned metadata is not authority
to publish. The production integration must revalidate before publication.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import re
from typing import BinaryIO

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from courtmon.signed_updates import (
    CHANNEL, PACKAGE_ONLY_FORMAT, MAX_MANIFEST, SignedUpdateError,
    verify_manifest,
)

PRODUCT = "CourtMonitor-commercial"
PACKAGE = "CourtMonitor-commercial-win64.zip"


@dataclass(frozen=True)
class ApprovedRelease:
    product: str
    channel: str
    build: int
    version: str
    manifest_sha256: str
    public_der_sha256: str
    origin: str
    previous_build: int


@dataclass(frozen=True)
class ValidatedRelease:
    build: int
    version: str
    relative_package: str
    package_sha256: str
    package_size: int
    manifest_sha256: str


def validate_intake(
    approval: ApprovedRelease, manifest: bytes, public_pem: bytes,
    package: BinaryIO, now: datetime,
) -> ValidatedRelease:
    """Check one package-only release; never fetch URLs, extract or publish."""
    if (
        approval.product != PRODUCT or approval.channel != CHANNEL
        or type(approval.build) is not int
        or type(approval.previous_build) is not int
        or not 0 <= approval.previous_build < approval.build <= 2**31 - 1
        or not isinstance(approval.version, str)
        or not re.fullmatch(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}", approval.version)
        or not isinstance(approval.origin, str)
        or not re.fullmatch(r"https://[a-z0-9]+(?:[.-][a-z0-9]+)+", approval.origin)
        or not isinstance(approval.manifest_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", approval.manifest_sha256)
        or not isinstance(approval.public_der_sha256, str)
        or not re.fullmatch(r"[0-9a-f]{64}", approval.public_der_sha256)
        or not isinstance(now, datetime) or now.utcoffset() is None
    ):
        raise SignedUpdateError("invalid or unapproved release metadata")
    if (type(manifest) is not bytes or len(manifest) > MAX_MANIFEST
            or hashlib.sha256(manifest).hexdigest() != approval.manifest_sha256):
        raise SignedUpdateError("manifest is not the approved snapshot")
    try:
        if type(public_pem) is not bytes or len(public_pem) > 4096:
            raise ValueError
        key = serialization.load_pem_public_key(public_pem)
        if not isinstance(key, Ed25519PublicKey):
            raise ValueError
        der = key.public_bytes(serialization.Encoding.DER,
                               serialization.PublicFormat.SubjectPublicKeyInfo)
        if hashlib.sha256(der).hexdigest() != approval.public_der_sha256:
            raise ValueError
    except (ValueError, TypeError):
        raise SignedUpdateError("unapproved update public key") from None

    manifest_path = "/commercial/windows-x64/updates/manifest-v2.json"
    payload = verify_manifest(
        manifest, public_pem, approval.origin + manifest_path,
        approval.previous_build, now=now,
    )
    if (payload["format"] != PACKAGE_ONLY_FORMAT
            or payload["build"] != approval.build
            or payload["version"] != approval.version
            or set(payload) - {"format", "channel", "build", "version",
                               "issued_at", "expires_at", "notes", "assets"}):
        raise SignedUpdateError("release does not match approval")
    asset = payload["assets"]["package"]
    relative = f"commercial/windows-x64/packages/b{approval.build}/{PACKAGE}"
    if asset["url"] != approval.origin + "/" + relative:
        raise SignedUpdateError("package URL is not the exact immutable location")

    digest = hashlib.sha256()
    remaining = asset["size"]
    prefix = b""
    while remaining:
        block = package.read(min(remaining, 256 * 1024))
        if type(block) is not bytes or not block or len(block) > remaining:
            raise SignedUpdateError("package size differs")
        if len(prefix) < 4:
            prefix = (prefix + block)[:4]
        digest.update(block)
        remaining -= len(block)
    if package.read(1) != b"" or prefix != b"PK\x03\x04":
        raise SignedUpdateError("package size or header differs")
    if digest.hexdigest() != asset["sha256"]:
        raise SignedUpdateError("package digest differs")

    return ValidatedRelease(approval.build, approval.version, relative,
                            asset["sha256"], asset["size"], approval.manifest_sha256)
