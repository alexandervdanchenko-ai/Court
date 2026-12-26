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
PERSONAL_REPO = "alexandervdanchenko-ai/Court"
PERSONAL_BOT = "github-actions[bot]"
PERSONAL_ASSET_API = f"https://api.github.com/repos/{PERSONAL_REPO}/releases/assets/"
PERSONAL_ASSET_WEB = f"https://github.com/{PERSONAL_REPO}/releases/download/"


def _positive_id(value):
    return type(value) is int and 0 < value <= 2**63 - 1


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
    """Snapshot stable personal metadata admitted by the personal updater."""
    if not isinstance(release, dict):
        raise ValueError("Missing personal latest")
    tag = release.get("tag_name")
    if (not _positive_id(release.get("id")) or not isinstance(tag, str)
            or not PERSONAL_TAG.fullmatch(tag) or int(tag.rsplit("-build", 1)[1]) > 2**31 - 1
            or release.get("draft") is not False or release.get("prerelease") is not False):
        raise ValueError("Not a published personal release")
    author = release.get("author")
    body = release.get("body")
    if (not isinstance(author, dict) or author.get("login") != PERSONAL_BOT
            or (body is not None and not isinstance(body, str))):
        raise ValueError("Untrusted personal release metadata")
    assets = release.get("assets")
    if not isinstance(assets, list) or not 1 <= len(assets) <= len(PERSONAL_ASSETS):
        raise ValueError("Missing personal assets")
    names, ids, snapshot = set(), set(), []
    for asset in assets:
        if not isinstance(asset, dict):
            raise ValueError("Malformed personal asset")
        name, aid, size = asset.get("name"), asset.get("id"), asset.get("size")
        uploader, digest = asset.get("uploader"), asset.get("digest")
        if (not isinstance(name, str) or name not in PERSONAL_ASSETS or name in names
                or not _positive_id(aid) or aid in ids
                or type(size) is not int or size <= 0 or asset.get("state") != "uploaded"
                or not isinstance(uploader, dict) or uploader.get("login") != PERSONAL_BOT
                or not isinstance(digest, str)
                or re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest) is None):
            raise ValueError("Untrusted personal asset metadata")
        if (asset.get("url") != PERSONAL_ASSET_API + str(aid)
                or asset.get("browser_download_url") != PERSONAL_ASSET_WEB + tag + "/" + name):
            raise ValueError("Personal asset is outside the expected channel")
        names.add(name)
        ids.add(aid)
        snapshot.append((name, aid, size, digest.lower(), asset["state"], uploader["login"],
                         asset["url"], asset["browser_download_url"]))
    if "CourtMonitor.exe" not in names:
        raise ValueError("Missing personal runtime asset")
    # Keep the existing 3-part identity API, but compare admitted content metadata,
    # not just names. Volatile counters/timestamps are deliberately excluded.
    return release["id"], tag, (author["login"], body, tuple(sorted(snapshot)))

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
            or type(build) is not int or not 1 <= build <= 2**31 - 1):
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
