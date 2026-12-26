"""Pure verifier for the Windows GitHub Actions release step.

No API calls, tag creation or publication in this script. The workflow supplies
JSON returned by GitHub and the exact local build assets. Fail closed on any
ambiguity; do not modify existing releases or tags to recover.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys


class ReleaseGuardError(RuntimeError):
    pass


BOT = "github-actions[bot]"
REPO = "alexandervdanchenko-ai/Court"
ASSET_API = f"https://api.github.com/repos/{REPO}/releases/assets/"
ASSET_WEB = f"https://github.com/{REPO}/releases/download/"
PERSONAL_TAG = re.compile(r"v((?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5}))-build([1-9][0-9]{0,9})\Z", re.ASCII)
ASSETS = {
    "CourtMonitor.exe": "dist/CourtMonitor.exe",
    "CourtMonitorSetup.exe": "installer_out/CourtMonitorSetup.exe",
    "CourtMonitor-win64.zip": "dist/package/CourtMonitor-win64.zip",
}


def _positive_id(value):
    return type(value) is int and 0 < value <= 2**63 - 1


def validate_tag(tag):
    match = PERSONAL_TAG.fullmatch(tag) if isinstance(tag, str) else None
    if match is None or int(match.group(2)) > 2**31 - 1:
        raise ReleaseGuardError("Invalid Windows release tag.")


def releases(pages):
    # gh api --paginate --slurp returns an array of pages (REST arrays).
    if not isinstance(pages, list) or not pages or not all(isinstance(p, list) for p in pages):
        raise ReleaseGuardError("Cannot verify complete release listing.")
    rows = [r for page in pages for r in page]
    if not all(isinstance(r, dict) and isinstance(r.get("tag_name"), str) for r in rows):
        raise ReleaseGuardError("Malformed release listing.")
    return rows


def absent(pages, tag):
    validate_tag(tag)
    if any(r["tag_name"] == tag for r in releases(pages)):
        raise ReleaseGuardError("Release tag already has a release or draft; refusing overwrite.")


def verify_ref(raw, tag, sha):
    validate_tag(tag)
    if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ReleaseGuardError("Invalid tested commit identity.")
    obj = raw.get("object") if isinstance(raw, dict) else None
    if (not isinstance(obj, dict) or raw.get("ref") != "refs/tags/" + tag
            or obj.get("type") != "commit" or obj.get("sha") != sha):
        raise ReleaseGuardError("Release tag does not point to the exact tested commit.")


def _local_asset(path):
    if not path.is_file():
        raise ReleaseGuardError("Required local build asset is missing.")
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            size += len(chunk)
            h.update(chunk)
    if size <= 0:
        raise ReleaseGuardError("Empty local build asset.")
    return size, "sha256:" + h.hexdigest()


def verify_release(raw, tag, *, draft, root, release_id=None):
    validate_tag(tag)
    if (not isinstance(raw, dict) or raw.get("tag_name") != tag
            or not _positive_id(raw.get("id"))
            or raw.get("draft") is not draft or raw.get("prerelease") is not False
            or (release_id is not None and raw["id"] != release_id)):
        raise ReleaseGuardError("Unexpected release identity or publication state.")
    author = raw.get("author")
    if not isinstance(author, dict) or author.get("login") != BOT:
        raise ReleaseGuardError("Release author is not the GitHub Actions bot.")
    assets = raw.get("assets")
    if not isinstance(assets, list) or len(assets) != len(ASSETS):
        raise ReleaseGuardError("Release assets are incomplete or unexpected.")
    if raw.get("body") is not None and not isinstance(raw["body"], str):
        raise ReleaseGuardError("Unexpected release body.")
    seen = set()
    seen_ids = set()
    for asset in assets:
        if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
            raise ReleaseGuardError("Malformed release asset.")
        name, aid = asset["name"], asset.get("id")
        uploader = asset.get("uploader")
        if (name not in ASSETS or name in seen or asset.get("state") != "uploaded"
                or not _positive_id(aid) or aid in seen_ids
                or not isinstance(uploader, dict) or uploader.get("login") != BOT):
            raise ReleaseGuardError("Unexpected, duplicate or untrusted release asset.")
        # Match the personal updater's already-required repository/tag metadata
        # on the draft before publication, and again on published readback.
        if (asset.get("url") != ASSET_API + str(aid)
                or asset.get("browser_download_url") != ASSET_WEB + tag + "/" + name):
            raise ReleaseGuardError("Release asset is outside the expected channel.")
        seen.add(name)
        seen_ids.add(aid)
        size, digest = _local_asset(Path(root) / ASSETS[name])
        if type(asset.get("size")) is not int or asset["size"] != size or asset.get("digest") != digest:
            raise ReleaseGuardError("GitHub asset size or SHA256 does not match local build.")
    return raw["id"]


def find_draft(pages, tag, root):
    matches = [r for r in releases(pages) if r["tag_name"] == tag]
    if len(matches) != 1:
        raise ReleaseGuardError("Expected exactly one newly created draft.")
    return verify_release(matches[0], tag, draft=True, root=root)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=("absent", "ref", "draft", "published"))
    parser.add_argument("json_file", type=Path)
    parser.add_argument("tag")
    parser.add_argument("--sha")
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--release-id", type=int)
    args = parser.parse_args(argv)
    try:
        raw = json.loads(args.json_file.read_text(encoding="utf-8"))
        if args.mode == "absent":
            absent(raw, args.tag)
        elif args.mode == "ref":
            verify_ref(raw, args.tag, args.sha)
        elif args.mode == "draft":
            # The only output is the verified numeric release ID.
            print(find_draft(raw, args.tag, args.root))
        elif args.mode == "published":
            if args.release_id is None:
                raise ReleaseGuardError("Verified draft release ID is required.")
            verify_release(raw, args.tag, draft=False, root=args.root, release_id=args.release_id)
    except (OSError, ValueError, RecursionError, ReleaseGuardError) as exc:
        # Never dump raw API payloads, local paths or credential-bearing data.
        message = str(exc) if isinstance(exc, ReleaseGuardError) else "Cannot read release evidence."
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
