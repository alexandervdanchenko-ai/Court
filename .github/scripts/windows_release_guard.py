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
ASSETS = {
    "CourtMonitor.exe": "dist/CourtMonitor.exe",
    "CourtMonitorSetup.exe": "installer_out/CourtMonitorSetup.exe",
    "CourtMonitor-win64.zip": "dist/package/CourtMonitor-win64.zip",
}


def validate_tag(tag):
    if not isinstance(tag, str) or not re.fullmatch(r"v[0-9]+\.[0-9]+\.[0-9]+-build[0-9]+", tag):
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
            or type(raw.get("id")) is not int or raw["id"] <= 0
            or raw.get("draft") is not draft or raw.get("prerelease") is not False
            or (release_id is not None and raw["id"] != release_id)):
        raise ReleaseGuardError("Unexpected release identity or publication state.")
    author = raw.get("author")
    if not isinstance(author, dict) or author.get("login") != BOT:
        raise ReleaseGuardError("Release author is not the GitHub Actions bot.")
    assets = raw.get("assets")
    if not isinstance(assets, list) or len(assets) != len(ASSETS):
        raise ReleaseGuardError("Release assets are incomplete or unexpected.")
    seen = set()
    for asset in assets:
        if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
            raise ReleaseGuardError("Malformed release asset.")
        name = asset["name"]
        uploader = asset.get("uploader")
        if (name not in ASSETS or name in seen or asset.get("state") != "uploaded"
                or not isinstance(uploader, dict) or uploader.get("login") != BOT):
            raise ReleaseGuardError("Unexpected, duplicate or untrusted release asset.")
        seen.add(name)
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
