"""Offline release evidence guard. No API, publication, token, or workflow entry.

Not wired into live personal/commercial updater or release jobs. Values come
from an independently reviewed build and read-back; missing evidence denies.
"""
from dataclasses import dataclass
from datetime import datetime
import hashlib
import re
from urllib.parse import urlsplit
from courtmon import signed_updates as signed


class IsolationError(ValueError):
    """Fixed error code; never include raw release or credential-bearing data."""


BOT = "github-actions[bot]"
PERSONAL = frozenset({"CourtMonitor.exe", "CourtMonitorSetup.exe", "CourtMonitor-win64.zip"})
VERSION = r"(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})\.(?:0|[1-9][0-9]{0,5})"
TAG = re.compile(r"v(" + VERSION + r")-build([1-9][0-9]{0,9})\Z", re.ASCII)
COMMERCIAL_TAG = re.compile(r"commercial-v(" + VERSION + r")-build([1-9][0-9]{0,9})\Z", re.ASCII)
SHA = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
COMMIT = re.compile(r"[0-9a-f]{40}\Z", re.ASCII)
NAMESPACE = "/commercial/windows-x64/"


def _need(condition, code):
    if not condition:
        raise IsolationError(code)


def _positive(value):
    return type(value) is int and value > 0


def _tag(value, pattern):
    m = pattern.fullmatch(value) if isinstance(value, str) else None
    _need(m is not None, "TAG_NAMESPACE")
    build = int(m.group(2))
    _need(build <= 2**31 - 1, "BUILD_RANGE")
    return m.group(1), build


def _immutable_assets(rows, names):
    _need(isinstance(rows, list) and len(rows) == len(names), "ASSET_SET")
    result, asset_ids = {}, set()
    for item in rows:
        _need(isinstance(item, dict), "ASSET_RECORD")
        name, aid, size, digest = item.get("name"), item.get("id"), item.get("size"), item.get("digest")
        uploader = item.get("uploader")
        _need(isinstance(name, str) and name in names and name not in result
              and _positive(aid) and aid not in asset_ids and _positive(size)
              and isinstance(digest, str) and digest.startswith("sha256:")
              and SHA.fullmatch(digest[7:]) is not None
              and item.get("state") == "uploaded"
              and isinstance(uploader, dict) and uploader.get("login") == BOT,
              "ASSET_IDENTITY")
        result[name] = (name, aid, size, digest[7:])
        asset_ids.add(aid)
    return tuple(sorted(result.values()))


@dataclass(frozen=True)
class ReleaseIdentity:
    release_id: int
    tag: str
    assets: tuple


def _release(raw, tag, names, *, draft):
    _need(isinstance(raw, dict), "RELEASE_RECORD")
    author = raw.get("author")
    _need(raw.get("tag_name") == tag and _positive(raw.get("id"))
          and raw.get("draft") is draft and raw.get("prerelease") is False
          and isinstance(author, dict) and author.get("login") == BOT,
          "RELEASE_IDENTITY")
    return ReleaseIdentity(raw["id"], tag, _immutable_assets(raw.get("assets"), names))


def personal_latest_identity(raw, expected_tag):
    """Strict stable personal snapshot, never a fallback for commercial."""
    _tag(expected_tag, TAG)
    return _release(raw, expected_tag, PERSONAL, draft=False)


def commercial_absent(release_pages, *, complete_listing, tag, ref_http_status,
                      repository_read_verified):
    """Pre-create evidence only; never qualifies an API failure as absence."""
    _tag(tag, COMMERCIAL_TAG)
    _need(complete_listing is True and repository_read_verified is True
          and type(ref_http_status) is int and ref_http_status == 404
          and isinstance(release_pages, list) and bool(release_pages)
          and all(isinstance(page, list) for page in release_pages), "ABSENCE_UNPROVEN")
    rows = [row for page in release_pages for row in page]
    _need(all(isinstance(row, dict) and isinstance(row.get("tag_name"), str) for row in rows),
          "ABSENCE_UNPROVEN")
    _need(not any(row["tag_name"] == tag for row in rows), "TAG_ALREADY_EXISTS")
    return {"absence_evidence": True, "release_authorized": False}


def _commercial_names(tag):
    return {"package": "CourtMonitorCommercial-" + tag + "-win64.zip",
            "setup": "CourtMonitorCommercialSetup-" + tag + ".exe",
            "manifest": "CourtMonitorCommercial-update-" + tag + ".json"}


def _verify_ref(raw, tag, expected_source_sha):
    _need(isinstance(expected_source_sha, str) and COMMIT.fullmatch(expected_source_sha) is not None,
          "UNVERIFIED_SOURCE")
    obj = raw.get("object") if isinstance(raw, dict) else None
    _need(isinstance(obj, dict) and raw.get("ref") == "refs/tags/" + tag
          and obj.get("type") == "commit" and obj.get("sha") == expected_source_sha,
          "TAG_SOURCE_MISMATCH")


def _digest(raw):
    _need(isinstance(raw, bytes), "MANIFEST_BYTES_REQUIRED")
    return hashlib.sha256(raw).hexdigest()


def _trusted_manifest_url(url):
    try:
        host, port = signed.origin(url)
        path = urlsplit(url).path
    except signed.SignedUpdateError:
        raise IsolationError("MANIFEST_ORIGIN") from None
    except ValueError:
        raise IsolationError("MANIFEST_ORIGIN") from None
    # The existing repo-global releases/latest and direct GitHub assets are
    # not the commercial updater's dedicated same-origin service.
    _need(port == 443 and path == NAMESPACE + "latest.json"
          and re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", host, re.ASCII) is not None
          and not host.replace(".", "").isdigit()
          and not any(host == d or host.endswith("." + d)
                      for d in ("github.com", "githubusercontent.com", "github.io",
                                "invalid", "localhost", "local", "test")),
          "MANIFEST_ORIGIN")
    return (host, port)


@dataclass(frozen=True, repr=False)
class PublicationEvidence:
    latest_before: ReleaseIdentity
    draft: ReleaseIdentity
    source_sha: str
    manifest_url: str
    manifest_sha256: str
    package_url: str
    package_size: int
    package_sha256: str
    manifest_key_sha256: str
    previous_build: int
    # A caller cannot treat this as authorization; publisher must independently
    # attest exact submitted request and verify externally retrieved post-state.
    ready_to_publish: bool = False


def preflight(*, personal_before, expected_personal_tag, plan, commercial_draft,
              tag_ref, expected_source_sha, local_artifacts, raw_manifest,
              trusted_public_key, trusted_manifest_url, current_build, now):
    """Validate reviewed evidence, not perform or authorize publication."""
    latest = personal_latest_identity(personal_before, expected_personal_tag)
    _need(isinstance(plan, dict)
          and set(plan) == {"tag", "target_commit", "create_draft", "publish_request"}
          and plan.get("target_commit") == expected_source_sha
          and plan.get("create_draft") is True
          and isinstance(plan.get("publish_request"), dict)
          and set(plan["publish_request"]) == {"draft", "make_latest"}
          and plan["publish_request"].get("draft") is False
          and plan["publish_request"].get("make_latest") == "false",
          "EXPLICIT_NONLATEST_REQUIRED")
    tag = plan["tag"]
    version, build = _tag(tag, COMMERCIAL_TAG)
    _need(type(current_build) is int and 0 <= current_build < build, "BUILD_MONOTONIC")
    names = _commercial_names(tag)
    _need(not (set(names.values()) & PERSONAL), "PERSONAL_ASSET_COLLISION")
    _verify_ref(tag_ref, tag, expected_source_sha)
    draft = _release(commercial_draft, tag, set(names.values()), draft=True)
    _need(draft.release_id != latest.release_id
          and not ({a[1] for a in draft.assets} & {a[1] for a in latest.assets}),
          "PERSONAL_RELEASE_COLLISION")
    _need(isinstance(local_artifacts, dict) and set(local_artifacts) == set(names.values()),
          "LOCAL_ARTIFACT_SET")
    for name, _aid, size, sha in draft.assets:
        item = local_artifacts[name]
        _need(isinstance(item, dict) and set(item) == {"size", "sha256"}
              and type(item["size"]) is int and item["size"] == size
              and item["sha256"] == sha, "LOCAL_ARTIFACT_MISMATCH")
    _need(isinstance(raw_manifest, bytes) and 0 < len(raw_manifest) <= signed.MAX_MANIFEST,
          "MANIFEST_BYTES_REQUIRED")
    _need(isinstance(trusted_public_key, bytes) and 0 < len(trusted_public_key) <= 4096
          and isinstance(now, datetime) and now.tzinfo is not None, "TRUSTED_EVIDENCE_REQUIRED")
    _need(local_artifacts[names["manifest"]]["size"] == len(raw_manifest)
          and local_artifacts[names["manifest"]]["sha256"] == _digest(raw_manifest),
          "MANIFEST_ARTIFACT_MISMATCH")
    host = _trusted_manifest_url(trusted_manifest_url)
    try:
        payload = signed.verify_manifest(raw_manifest, trusted_public_key,
                                         trusted_manifest_url, current_build, now=now)
    except (signed.SignedUpdateError, ValueError, TypeError):
        raise IsolationError("SIGNED_MANIFEST_REJECTED") from None
    _need(payload.get("format") == signed.PACKAGE_ONLY_FORMAT
          and payload.get("channel") == signed.CHANNEL
          and payload.get("version") == version and payload.get("build") == build,
          "COMMERCIAL_MANIFEST_IDENTITY")
    asset = payload["assets"]["package"]
    _need(signed.origin(asset["url"]) == host
          and urlsplit(asset["url"]).path == NAMESPACE + tag + "/" + names["package"],
          "PACKAGE_NAMESPACE")
    _need(asset["size"] == local_artifacts[names["package"]]["size"]
          and asset["sha256"] == local_artifacts[names["package"]]["sha256"],
          "SIGNED_PACKAGE_MISMATCH")
    return PublicationEvidence(latest, draft, expected_source_sha, trusted_manifest_url,
                               _digest(raw_manifest), asset["url"], asset["size"], asset["sha256"],
                               _digest(trusted_public_key), current_build)


def postflight(evidence, *, personal_after, commercial_published, tag_ref,
               submitted_publish_request, manifest_delivery, package_delivery,
               trusted_public_key, now):
    """Recheck exact published identity, unchanged personal latest and delivery.

    The caller supplies independent real read-back only after future approval.
    No release data is fetched here. A mismatch is STOP, not automatic repair.
    """
    _need(isinstance(evidence, PublicationEvidence) and evidence.ready_to_publish is False,
          "UNVERIFIED_PREFLIGHT")
    _need(isinstance(submitted_publish_request, dict)
          and set(submitted_publish_request) == {"draft", "make_latest", "release_id"}
          and submitted_publish_request["draft"] is False
          and submitted_publish_request["make_latest"] == "false"
          and type(submitted_publish_request["release_id"]) is int
          and submitted_publish_request["release_id"] == evidence.draft.release_id,
          "NONLATEST_REQUEST_NOT_ATTESTED")
    after = personal_latest_identity(personal_after, evidence.latest_before.tag)
    _need(after == evidence.latest_before, "PERSONAL_LATEST_CHANGED")
    tag = evidence.draft.tag
    _verify_ref(tag_ref, tag, evidence.source_sha)
    published = _release(commercial_published, tag, set(_commercial_names(tag).values()), draft=False)
    _need(published == evidence.draft, "COMMERCIAL_RELEASE_CHANGED")
    _need(isinstance(manifest_delivery, dict)
          and set(manifest_delivery) == {"status", "redirects", "url", "body"}
          and type(manifest_delivery["status"]) is int and manifest_delivery["status"] == 200
          and type(manifest_delivery["redirects"]) is int and manifest_delivery["redirects"] == 0
          and manifest_delivery["url"] == evidence.manifest_url
          and isinstance(manifest_delivery["body"], bytes)
          and 0 < len(manifest_delivery["body"]) <= signed.MAX_MANIFEST
          and _digest(manifest_delivery["body"]) == evidence.manifest_sha256,
          "MANIFEST_DELIVERY_MISMATCH")
    _need(isinstance(trusted_public_key, bytes) and 0 < len(trusted_public_key) <= 4096
          and _digest(trusted_public_key) == evidence.manifest_key_sha256
          and isinstance(now, datetime) and now.tzinfo is not None, "TRUSTED_EVIDENCE_REQUIRED")
    try:
        payload = signed.verify_manifest(manifest_delivery["body"], trusted_public_key,
            evidence.manifest_url, evidence.previous_build, now=now)
    except (signed.SignedUpdateError, ValueError, TypeError):
        raise IsolationError("SIGNED_MANIFEST_REJECTED") from None
    version, build = _tag(tag, COMMERCIAL_TAG)
    _need(payload.get("format") == signed.PACKAGE_ONLY_FORMAT and payload.get("channel") == signed.CHANNEL
          and payload.get("version") == version and payload.get("build") == build
          and payload["assets"]["package"] == {"url": evidence.package_url,
              "size": evidence.package_size, "sha256": evidence.package_sha256}, "SIGNED_PACKAGE_MISMATCH")
    _need(isinstance(package_delivery, dict)
          and set(package_delivery) == {"status", "redirects", "url", "size", "sha256"}
          and type(package_delivery["status"]) is int and package_delivery["status"] == 200
          and type(package_delivery["redirects"]) is int and package_delivery["redirects"] == 0
          and package_delivery["url"] == evidence.package_url
          and type(package_delivery["size"]) is int and package_delivery["size"] == evidence.package_size
          and package_delivery["sha256"] == evidence.package_sha256,
          "PACKAGE_DELIVERY_MISMATCH")
    # Deliberately never states publish/payment/install authorization.
    return {"channel_isolation_evidence": True, "release_authorized": False}
