"""Pure commercial release namespace guard. Does not publish or authenticate artifacts.

Run only as part of the future explicitly approved release procedure. Never use
these return values as proof that a binary was built, signed or tested.
"""
import re
from urllib.parse import urlsplit

COMMERCIAL_REF = "refs/heads/develop/commercial"
CHANNEL = "commercial-windows-x64"
ASSET = "CourtMonitorCommercialSetup.exe"
PERSONAL_TAG = re.compile(r"v(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})-build[1-9][0-9]{0,9}\Z", re.ASCII)
VERSION = re.compile(r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\Z", re.ASCII)
SHA = re.compile(r"[0-9a-f]{40}\Z", re.ASCII)
PERSONAL_ASSETS = {"CourtMonitor.exe", "CourtMonitorSetup.exe", "CourtMonitor-win64.zip"}


def _positive_id(value):
    return type(value) is int and value > 0


def _https_origin(url):
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 or c == "\\" for c in url):
        raise ValueError("Invalid manifest URL")
    p = urlsplit(url)
    host = (p.hostname or "").rstrip(".").lower()
    # This is a namespace check, not signature/trust validation.
    if (p.scheme != "https" or not p.hostname or p.username or p.password
            or p.fragment or p.query or host.endswith((".invalid", ".localhost", ".test", ".github.com", ".githubusercontent.com"))
            or host == "localhost" or not p.path or p.path == "/"
            or host in {"github.com", "githubusercontent.com"}):
        raise ValueError("Commercial updates require the separate HTTPS service")
    return url


def personal_latest_identity(release):
    """Snapshot a real personal latest release before publication."""
    if not isinstance(release, dict):
        raise ValueError("Missing personal latest")
    tag = release.get("tag_name")
    if (not _positive_id(release.get("id")) or not isinstance(tag, str)
            or not PERSONAL_TAG.fullmatch(tag) or release.get("draft") is not False
            or release.get("prerelease") is not False):
        raise ValueError("Not a published personal release")
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError("Missing personal assets")
    names = [a.get("name") for a in assets if isinstance(a, dict)]
    if (len(names) != len(assets) or any(not isinstance(n, str) for n in names)
            or len(set(names)) != len(names) or not set(names) <= PERSONAL_ASSETS
            or "CourtMonitor.exe" not in names):
        raise ValueError("Wrong personal asset namespace")
    return release["id"], tag, tuple(sorted(names))


def ensure_latest_unchanged(before, after):
    """Fail closed on any change; review manually, never overwrite a release."""
    if personal_latest_identity(before) != personal_latest_identity(after):
        raise ValueError("Personal latest changed during publication")


def release_intent(*, ref, sha, version, build, commercial_build, channel,
                   manifest_url, assets, known_tags, personal_latest):
    """Build a namespace-only draft/publish intent; no network and no credentials."""
    if ref != COMMERCIAL_REF or commercial_build is not True or channel != CHANNEL:
        raise ValueError("Wrong branch or build identity")
    if (not isinstance(sha, str) or not SHA.fullmatch(sha)
            or not isinstance(version, str) or not VERSION.fullmatch(version)
            or type(build) is not int or not 1 <= build <= 9999999999):
        raise ValueError("Invalid commit/version/build")
    _https_origin(manifest_url)
    if type(assets) not in (list, tuple) or tuple(assets) != (ASSET,):
        raise ValueError("Only the separately named commercial installer is a release asset")
    if type(known_tags) not in (list, tuple, set, frozenset) or any(
            not isinstance(t, str) for t in known_tags):
        raise ValueError("Complete tag inventory required")
    _, latest_tag, _ = personal_latest_identity(personal_latest)
    if latest_tag not in known_tags:
        raise ValueError("Tag inventory does not include personal latest")
    tag = f"commercial-windows-v{version}-build{build}"
    if tag in known_tags:
        raise ValueError("Existing commercial tag; never overwrite")
    return {
        "tag": tag, "asset": ASSET,
        "draft": {"tag_name": tag, "target_commitish": sha, "draft": True,
                  "prerelease": False, "make_latest": "false"},
        "publish": {"draft": False, "make_latest": "false"},
        "signed_manifest": manifest_url,
    }
