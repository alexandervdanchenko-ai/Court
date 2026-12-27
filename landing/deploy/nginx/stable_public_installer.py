"""Source-only stable public installer review contract; no actuator or I/O.

The caller supplies independently verified records; this module neither verifies
Authenticode/Ed25519 nor grants publication authority. No live config, routing,
file installation or command execution is performed.
"""
from dataclasses import dataclass
import hashlib
import re

ROUTE = "/commercial/windows-x64/installers/CourtMonitor-Commercial-Setup.exe"
PUBLIC_ROOT = "/srv/courtmon-commercial-public/releases"
FIRST_PUBLIC_BUILD = 65215
CHANNEL = "commercial-windows-x64"
REQUIRED_PARENT_HEADERS = frozenset({
    "Content-Security-Policy", "X-Content-Type-Options", "X-Frame-Options",
    "Referrer-Policy", "Permissions-Policy", "Cross-Origin-Resource-Policy",
    "X-Robots-Tag", "Cache-Control",
})


def digest(data):
    return hashlib.sha256(data).hexdigest()


def valid_sha(s, length=64):
    return type(s) is str and re.fullmatch(r"[a-f0-9]{%d}" % length, s) is not None


def require(test, reason):
    if not test:
        raise ValueError(reason)


@dataclass(frozen=True)
class ReleaseReceipt:
    build: int
    source_commit: str
    inventory_sha256: str
    channel: str
    manifest_build: int
    signed_manifest_sha256: str
    package_sha256: str
    installer_sha256: str
    installer_bytes: int
    publisher_evidence: str
    native_acceptance: bool
    signed_manifest_verified: bool
    registration_trial_ready: bool
    owner_public_approval: bool


@dataclass(frozen=True)
class Readback:
    """Independent byte count/digest from the exact immutable public-only file."""
    path: str
    size: int
    sha256: str
    regular_no_symlink_root_controlled: bool


@dataclass(frozen=True)
class ParentReview:
    """Independent review of effective TLS server config, never inferred here."""
    headers: frozenset
    cache_no_store_for_alias: bool
    exact_installer_location_count: int
    account_update_acl_unchanged: bool
    public_static_access_inherited: bool
    existing_installer_state: str


@dataclass(frozen=True)
class Candidate:
    build: int
    artifact: str
    sha256: str
    size: int
    fragment: bytes
    replace_existing_exact_location: bool


def artifact_path(build):
    require(type(build) is int and FIRST_PUBLIC_BUILD <= build <= 65535, "invalid public build")
    return f"{PUBLIC_ROOT}/b{build}/CourtMonitor-Commercial-Setup-b{build}.exe"


def prepare(receipt, readback, parent, *, accepted_current_build, approved=False):
    """Render inert snippet ONLY after all supplied review evidence admits it.

    approved is a second, explicit operation-scope decision. False returns no
    fragment and leaves owner-only routes untouched.
    """
    if approved is not True:
        return None
    require(type(receipt) is ReleaseReceipt and type(readback) is Readback and type(parent) is ParentReview,
            "typed review evidence required")
    artifact = artifact_path(receipt.build)
    require(type(accepted_current_build) is int and accepted_current_build == receipt.build,
            "not the accepted current release")
    require(receipt.channel == CHANNEL and type(receipt.manifest_build) is int
            and receipt.manifest_build == receipt.build, "wrong generation or channel")
    require(valid_sha(receipt.source_commit, 40) and all(valid_sha(x) for x in (
        receipt.inventory_sha256, receipt.signed_manifest_sha256, receipt.package_sha256,
        receipt.installer_sha256)), "review digest shape")
    require(type(receipt.installer_bytes) is int and 0 < receipt.installer_bytes <= 2**31 - 1,
            "invalid installer length")
    require(receipt.publisher_evidence == "verified_trusted_authenticode"
            and receipt.native_acceptance is True and receipt.signed_manifest_verified is True
            and receipt.registration_trial_ready is True and receipt.owner_public_approval is True,
            "release, signature, trial or owner review incomplete")
    require(readback.path == artifact and type(readback.size) is int
            and readback.size == receipt.installer_bytes and readback.sha256 == receipt.installer_sha256
            and readback.regular_no_symlink_root_controlled is True,
            "public-only immutable file readback mismatch")
    # Do not silently drop inherited headers or bypass an existing private route.
    require(type(parent.headers) is frozenset and REQUIRED_PARENT_HEADERS <= parent.headers
            and parent.cache_no_store_for_alias is True and parent.account_update_acl_unchanged is True
            and parent.public_static_access_inherited is True,
            "parent header or ACL review incomplete")
    require(type(parent.exact_installer_location_count) is int
            and ((parent.exact_installer_location_count == 0 and parent.existing_installer_state == "absent")
                 or (parent.exact_installer_location_count == 1 and parent.existing_installer_state in ("owner_private_exact", "public_exact"))),
            "ambiguous existing installer route")
    fragment = (
        f"location = {ROUTE} {{\n"
        f"    if ($request_uri != {ROUTE}) {{ return 404; }}\n"
        '    if ($request_method !~ "^(GET|HEAD)$") { return 405; }\n'
        "    autoindex off;\n    disable_symlinks on;\n    access_log off;\n"
        "    gzip off;\n    max_ranges 0;\n    etag off;\n"
        "    if_modified_since off;\n    expires off;\n    open_file_cache off;\n"
        "    types { }\n    default_type application/octet-stream;\n"
        f"    alias {artifact};\n"
        "}\n"
    ).encode("ascii")
    return Candidate(receipt.build, artifact, receipt.installer_sha256, receipt.installer_bytes, fragment, parent.exact_installer_location_count == 1)


def planned_generation(current, proposed, *, expected_current_sha):
    """Pure generation-selection CAS model, no config install/reload."""
    require(type(proposed) is Candidate, "candidate required")
    require(current is None or type(current) is Candidate, "invalid current")
    actual = None if current is None else digest(current.fragment)
    require(actual == expected_current_sha, "current config changed")
    if current is not None:
        require(proposed.build > current.build, "not a forward release")
    return proposed


def planned_rollback(current, previous, *, expected_current_sha, accepted_previous_sha, approved=False):
    """Pure rollback model; previous bytes must be known, approved and retained."""
    require(approved is True and type(current) is Candidate, "separate rollback approval required")
    require(digest(current.fragment) == expected_current_sha, "current config changed")
    if previous is None:
        require(accepted_previous_sha is None, "invalid default rollback")
        return None
    require(type(previous) is Candidate and previous.build < current.build
            and digest(previous.fragment) == accepted_previous_sha, "wrong retained generation")
    return previous


def model_request(method, request_uri, public_candidate):
    """Synthetic reference for only the new public exact route.

    A closed plan returns 404 for this public reference. Existing owner-private
    routing is deliberately outside this model, and not overridden.
    """
    if request_uri != ROUTE or public_candidate is None:
        return 404, False
    if method not in ("GET", "HEAD"):
        return 405, False
    require(type(public_candidate) is Candidate, "invalid candidate")
    return 200, method == "GET"
