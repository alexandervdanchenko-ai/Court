"""Pure synthetic release-channel contract; no real release/server/key."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "packaging"))
import release_channel_isolation_guard as guard
from courtmon import signed_updates as signed

NOW = datetime(2026, 12, 25, 12, 0, 0, tzinfo=timezone.utc)
PTAG = "v0.69.3-build211"
CTAG = "commercial-v0.69.3-build65001"
SOURCE = "c"*40
URL = "https://updates.example.org/commercial/windows-x64/latest.json"
PACKAGE_SHA = "1"*64
SETUP_SHA = "2"*64


def asset(name, aid, size, sha):
    return {"name": name, "id": aid, "size": size, "digest": "sha256:"+sha,
            "state": "uploaded", "uploader": {"login": guard.BOT}}


def release(tag, rid, assets, draft=False):
    return {"tag_name": tag, "id": rid, "assets": assets, "draft": draft,
            "prerelease": False, "author": {"login": guard.BOT}}


class ReleaseIsolationTests(unittest.TestCase):
    def setUp(self):
        # Ephemeral test key in memory only, never actual key or file.
        self.key = Ed25519PrivateKey.generate()
        self.pub = self.key.public_key().public_bytes(serialization.Encoding.PEM,
                                                       serialization.PublicFormat.SubjectPublicKeyInfo)
        self.names = guard._commercial_names(CTAG)
        self.package_url = "https://updates.example.org/commercial/windows-x64/"+CTAG+"/"+self.names["package"]
        self.payload = {"format": signed.PACKAGE_ONLY_FORMAT, "channel": signed.CHANNEL,
                        "version": "0.69.3", "build": 65001,
                        "issued_at": "2026-12-25T11:00:00Z", "expires_at": "2026-12-26T11:00:00Z",
                        "assets": {"package": {"url": self.package_url, "size": 1_500_000, "sha256": PACKAGE_SHA}}}
        self.personal = release(PTAG, 100, [asset(n, i, 2_000_000+i, str(i)*64)
            for i,n in enumerate(sorted(guard.PERSONAL), 1)])
        self.plan = {"tag": CTAG, "target_commit": SOURCE, "create_draft": True,
                     "publish_request": {"draft": False, "make_latest": "false"}}
        self.ref = {"ref": "refs/tags/"+CTAG, "object": {"type": "commit", "sha": SOURCE}}
        self._wire()
        # If any regression introduces network calls, fail the test immediately.
        get_patch = patch.object(signed, "_get", side_effect=AssertionError("network forbidden"))
        read_patch = patch.object(signed, "_read_manifest", side_effect=AssertionError("network forbidden"))
        self.get = get_patch.start()
        self.addCleanup(get_patch.stop)
        self.read = read_patch.start()
        self.addCleanup(read_patch.stop)

    def _wire(self):
        raw = json.dumps({"payload": self.payload,
             "signature": base64.b64encode(self.key.sign(signed.canonical(self.payload))).decode()},
             separators=(",", ":")).encode()
        self.raw = raw
        self.local = {self.names["manifest"]: {"size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()},
                      self.names["package"]: {"size": 1_500_000, "sha256": PACKAGE_SHA},
                      self.names["setup"]: {"size": 2_000_000, "sha256": SETUP_SHA}}
        self.draft = release(CTAG, 200, [asset(name, 20+i, x["size"], x["sha256"])
                                          for i,(name,x) in enumerate(self.local.items())], draft=True)
        self.published = {**self.draft, "draft": False}
        self.manifest_delivery = {"status": 200, "redirects": 0, "url": URL, "body": raw}
        self.package_delivery = {"status": 200, "redirects": 0, "url": self.package_url,
                                 "size": 1_500_000, "sha256": PACKAGE_SHA}

    def pre(self, **kw):
        args = dict(personal_before=self.personal, expected_personal_tag=PTAG, plan=self.plan,
                    commercial_draft=self.draft, tag_ref=self.ref, expected_source_sha=SOURCE,
                    local_artifacts=self.local, raw_manifest=self.raw, trusted_public_key=self.pub,
                    trusted_manifest_url=URL, current_build=65000, now=NOW)
        args.update(kw)
        return guard.preflight(**args)

    def post(self, evidence, **kw):
        args = dict(personal_after=self.personal, commercial_published=self.published, tag_ref=self.ref,
                    submitted_publish_request={"draft": False, "make_latest": "false", "release_id": 200},
                    manifest_delivery=self.manifest_delivery, package_delivery=self.package_delivery,
                    trusted_public_key=self.pub, now=NOW)
        args.update(kw)
        return guard.postflight(evidence, **args)

    def test_exact_happy_path_never_authorizes_release(self):
        evidence = self.pre()
        self.assertFalse(evidence.ready_to_publish)
        self.assertEqual(self.post(evidence), {"channel_isolation_evidence": True, "release_authorized": False})
        self.get.assert_not_called()
        self.read.assert_not_called()

    def test_absence_requires_complete_authenticated_read_and_no_existing_tag(self):
        args = {"complete_listing": True, "tag": CTAG, "ref_http_status": 404,
                "repository_read_verified": True}
        self.assertEqual(guard.commercial_absent([[self.personal]], **args),
                         {"absence_evidence": True, "release_authorized": False})
        for overrides in ({"complete_listing": False}, {"ref_http_status": 403},
                          {"repository_read_verified": False}, {"ref_http_status": 200}):
            with self.assertRaises(guard.IsolationError):
                guard.commercial_absent([[self.personal]], **{**args, **overrides})
        with self.assertRaises(guard.IsolationError):
            guard.commercial_absent([[self.personal, self.draft]], **args)

    def test_personal_tag_anchor_rejects_foreign_or_partial(self):
        for tag in ("commercial-v0.69.3-build65001", PTAG+"-commercial",
                    "other-build211", "v0.69.3-build0211", "v0.69.3-build0"):
            raw = {**self.personal, "tag_name": tag}
            with self.assertRaises(guard.IsolationError):
                guard.personal_latest_identity(raw, tag)
        for kw in ({"draft": True}, {"prerelease": True}, {"author": {"login":"other"}},
                   {"assets": self.personal["assets"][:-1]}):
            with self.assertRaises(guard.IsolationError):
                self.pre(personal_before={**self.personal, **kw})

    def test_explicit_nonlatest_draft_required_no_implicit_defaults(self):
        for request in ({"draft":False}, {"draft":False,"make_latest":"true"},
                        {"draft":False,"make_latest":"legacy"}, {"draft":False,"make_latest":False},
                        {"draft":True,"make_latest":"false"}):
            with self.assertRaises(guard.IsolationError):
                self.pre(plan={**self.plan, "publish_request": request})
        with self.assertRaises(guard.IsolationError):
            self.pre(plan={**self.plan,"create_draft":False})
        with self.assertRaises(guard.IsolationError):
            self.pre(plan={**self.plan,"tag":PTAG})

    def test_commercial_asset_set_provenance_and_hash_collision_rejected(self):
        for change in ({"name":"CourtMonitor-win64.zip"}, {"id": self.personal["assets"][0]["id"]},
                       {"uploader":{"login":"manual"}}, {"digest":"sha256:"+"f"*64},
                       {"state":"pending"}):
            draft=deepcopy(self.draft)
            draft["assets"][0].update(change)
            with self.assertRaises(guard.IsolationError):
                self.pre(commercial_draft=draft)
        with self.assertRaises(guard.IsolationError):
            self.pre(commercial_draft={**self.draft,"id":self.personal["id"]})
        local=deepcopy(self.local)
        local[self.names["package"]]["sha256"]="f"*64
        with self.assertRaises(guard.IsolationError):
            self.pre(local_artifacts=local)

    def test_source_ref_and_commit_exact_not_branch_or_annotated_tag(self):
        for obj in ({"type":"commit","sha":"d"*40}, {"type":"tag","sha":SOURCE}):
            with self.assertRaises(guard.IsolationError):
                self.pre(tag_ref={**self.ref,"object":obj})
        with self.assertRaises(guard.IsolationError):
            self.pre(expected_source_sha="d"*40)
        with self.assertRaises(guard.IsolationError):
            self.pre(tag_ref={**self.ref, "ref":"refs/heads/main"})

    def test_signed_manifest_trust_identity_and_validity(self):
        alt=Ed25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        with self.assertRaises(guard.IsolationError):
            self.pre(trusted_public_key=alt)
        with self.assertRaises(guard.IsolationError):
            self.pre(now=NOW+timedelta(days=2))
        with self.assertRaises(guard.IsolationError):
            self.pre(current_build=65001)
        for value in (None, b"", b"bad"):
            with self.assertRaises(guard.IsolationError):
                self.pre(raw_manifest=value)
        for change in ({"channel":"personal"}, {"build":65002}, {"version":"0.69.4"},
                       {"format":signed.FORMAT}):
            old=deepcopy(self.payload)
            self.payload.update(change)
            self._wire()
            with self.assertRaises(guard.IsolationError):
                self.pre()
            self.payload=old
        self._wire()

    def test_signed_cross_origin_or_legacy_path_rejected(self):
        for url in ("https://other.example.org/commercial/windows-x64/"+CTAG+"/"+self.names["package"],
                    "https://updates.example.org/legacy/CourtMonitor-win64.zip",
                    "https://updates.example.org/commercial/windows-x64/"+CTAG+"/"+self.names["package"]+"?token=x"):
            self.payload["assets"]["package"]["url"]=url
            self._wire()
            with self.assertRaises(guard.IsolationError):
                self.pre()
        self.payload["assets"]["package"]["url"]=self.package_url
        self._wire()
        for url in ("https://api.github.com/commercial/windows-x64/latest.json",
                    "https://raw.githubusercontent.com/commercial/windows-x64/latest.json",
                    "https://updates.example.org:8443/commercial/windows-x64/latest.json",
                    "https://updates.example.org/latest.json"):
            with self.assertRaises(guard.IsolationError):
                self.pre(trusted_manifest_url=url)

    def test_signed_package_must_match_local_package(self):
        self.payload["assets"]["package"]["sha256"]="f"*64
        self._wire()
        with self.assertRaises(guard.IsolationError):
            self.pre()

    def test_post_rejects_changed_personal_latest_even_concurrent_valid_personal(self):
        evidence=self.pre()
        for change in ({"id":101}, {"tag_name":"v0.69.3-build212"}, {"draft":True}):
            with self.assertRaises(guard.IsolationError):
                self.post(evidence, personal_after={**self.personal, **change})
        after=deepcopy(self.personal)
        after["assets"][0]["digest"]="sha256:"+"f"*64
        with self.assertRaises(guard.IsolationError):
            self.post(evidence, personal_after=after)
        # Ordering of the otherwise identical asset list is not identity.
        self.assertTrue(self.post(evidence, personal_after={**self.personal,
            "assets":list(reversed(self.personal["assets"]))})["channel_isolation_evidence"])

    def test_post_rejects_missing_nonlatest_request_or_changed_commercial_release(self):
        evidence=self.pre()
        for request in ({"draft":False,"release_id":200}, {"draft":False,"make_latest":"true","release_id":200},
                        {"draft":False,"make_latest":"false","release_id":201}):
            with self.assertRaises(guard.IsolationError):
                self.post(evidence, submitted_publish_request=request)
        published=deepcopy(self.published)
        published["assets"][0]["id"]=999
        with self.assertRaises(guard.IsolationError):
            self.post(evidence, commercial_published=published)

    def test_post_delivery_must_be_same_exact_bytes_no_redirect_and_fresh(self):
        evidence=self.pre()
        for change in ({"status":302},{"redirects":1},{"url":URL+"?token=x"},{"body":b"changed"}):
            with self.assertRaises(guard.IsolationError):
                self.post(evidence, manifest_delivery={**self.manifest_delivery,**change})
        for change in ({"status":500},{"redirects":1},{"url":"https://other.example.org/pkg.zip"},
                       {"sha256":"f"*64},{"size":1}):
            with self.assertRaises(guard.IsolationError):
                self.post(evidence, package_delivery={**self.package_delivery,**change})
        with self.assertRaises(guard.IsolationError):
            self.post(evidence, now=NOW+timedelta(days=2))
        alt=Ed25519PrivateKey.generate().public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        with self.assertRaises(guard.IsolationError):
            self.post(evidence, trusted_public_key=alt)


if __name__ == "__main__":
    unittest.main()
