"""Offline fixture for Windows release provenance; no GitHub/network calls."""
import copy
import hashlib
from pathlib import Path
import tempfile
import unittest

import windows_release_guard as G


TAG = "v0.69.3-build999"
SHA = "a" * 40


class ReleaseGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        assets = []
        for aid, (name, rel) in enumerate(G.ASSETS.items(), 1000):
            body = ("fixture " + name).encode()
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body)
            assets.append({"name": name, "id": aid, "size": len(body), "state": "uploaded",
                "digest": "sha256:" + hashlib.sha256(body).hexdigest(),
                "url": G.ASSET_API + str(aid),
                "browser_download_url": G.ASSET_WEB + TAG + "/" + name,
                "uploader": {"login": G.BOT}})
        self.draft = {"id": 123, "tag_name": TAG, "draft": True, "prerelease": False,
                      "author": {"login": G.BOT}, "assets": assets}

    def verify(self, release):
        return G.verify_release(release, TAG, draft=True, root=self.root)

    def test_existing_release_or_draft_refuses_overwrite(self):
        G.absent([[{"tag_name": "older"}], []], TAG)
        for draft in (True, False):
            with self.assertRaises(G.ReleaseGuardError):
                G.absent([[{"tag_name": TAG, "draft": draft}]], TAG)

    def test_malformed_listing_is_not_absence(self):
        for raw in ({}, [], [{"tag_name": TAG}], [[{}]], [None]):
            with self.assertRaises(G.ReleaseGuardError):
                G.absent(raw, TAG)

    def test_exact_ref_only(self):
        good = {"ref": "refs/tags/" + TAG, "object": {"type": "commit", "sha": SHA}}
        G.verify_ref(good, TAG, SHA)
        for bad in ({"ref": good["ref"], "object": {"type": "commit", "sha": "b"*40}},
                    {"ref": good["ref"], "object": {"type": "tag", "sha": SHA}},
                    {"ref": "refs/tags/other", "object": good["object"]}):
            with self.assertRaises(G.ReleaseGuardError):
                G.verify_ref(bad, TAG, SHA)

    def test_exact_draft_selected_across_pages(self):
        self.assertEqual(G.find_draft([[{"tag_name": "old"}], [self.draft]], TAG, self.root), 123)
        for pages in ([[]], [[self.draft], [self.draft]]):
            with self.assertRaises(G.ReleaseGuardError):
                G.find_draft(pages, TAG, self.root)

    def test_wrong_draft_identity_and_author(self):
        for fields in ({"draft": False}, {"tag_name": "wrong"}, {"id": True},
                       {"prerelease": True}, {"author": {"login": "human"}}):
            with self.subTest(fields=fields), self.assertRaises(G.ReleaseGuardError):
                self.verify({**self.draft, **fields})

    def test_missing_duplicate_unexpected_asset_fails(self):
        for assets in (self.draft["assets"][:-1], self.draft["assets"]+[{"name": "extra"}],
                       [self.draft["assets"][0]]*3):
            with self.assertRaises(G.ReleaseGuardError):
                self.verify({**self.draft, "assets": assets})

    def test_uploader_state_exact_digest_and_size(self):
        for fields in ({"uploader": {"login": "human"}}, {"state": "new"},
                       {"digest": None}, {"digest": "sha256:"+"0"*64},
                       {"size": 0}, {"size": True}):
            wrong = copy.deepcopy(self.draft)
            wrong["assets"][0].update(fields)
            with self.subTest(fields=fields), self.assertRaises(G.ReleaseGuardError):
                self.verify(wrong)

    def test_runtime_admission_metadata_on_draft_and_published(self):
        for draft in (True, False):
            good = {**self.draft, "draft": draft, "body": "fixture"}
            self.assertEqual(G.verify_release(good, TAG, draft=draft, root=self.root), 123)
            for field in ("id", "url", "browser_download_url"):
                wrong = copy.deepcopy(good)
                wrong["assets"][0].pop(field)
                with self.subTest(draft=draft, missing=field), self.assertRaises(G.ReleaseGuardError):
                    G.verify_release(wrong, TAG, draft=draft, root=self.root)
            for changes in ({"id": True}, {"id": 2**63},
                            {"id": good["assets"][1]["id"]},
                            {"url": good["assets"][1]["url"]},
                            {"browser_download_url": good["assets"][1]["browser_download_url"]}):
                wrong = copy.deepcopy(good)
                wrong["assets"][0].update(changes)
                with self.subTest(draft=draft, changes=changes), self.assertRaises(G.ReleaseGuardError):
                    G.verify_release(wrong, TAG, draft=draft, root=self.root)
            for fields in ({"body": 1}, {"id": 2**63}):
                with self.subTest(draft=draft, fields=fields), self.assertRaises(G.ReleaseGuardError):
                    G.verify_release({**good, **fields}, TAG, draft=draft, root=self.root)

    def test_runtime_tag_grammar_and_bounds(self):
        for bad in ("v00.69.3-build1", "v0.69.3-build0", "v0.69.3-build01",
                    "v0.69.3-build2147483648", "v0000000.69.3-build1"):
            with self.subTest(tag=bad), self.assertRaises(G.ReleaseGuardError):
                G.validate_tag(bad)
        G.validate_tag("v0.69.3-build2147483647")

    def test_local_asset_changed_or_missing_fails(self):
        path = self.root / G.ASSETS["CourtMonitor.exe"]
        path.write_bytes(b"changed")
        with self.assertRaises(G.ReleaseGuardError):
            self.verify(self.draft)
        path.unlink()
        with self.assertRaises(G.ReleaseGuardError):
            self.verify(self.draft)

    def test_published_and_latest_must_match_verified_draft_id(self):
        published = {**self.draft, "draft": False}
        self.assertEqual(G.verify_release(published, TAG, draft=False, root=self.root, release_id=123),123)
        for raw in (self.draft, {**published, "id": 321}, {**published, "tag_name": "wrong"}):
            with self.assertRaises(G.ReleaseGuardError):
                G.verify_release(raw,TAG,draft=False,root=self.root,release_id=123)

    def test_workflow_main_only_and_ordered_fail_closed(self):
        workflow = (Path(__file__).resolve().parents[1] / "workflows" / "build.yml").read_text(encoding="utf-8")
        step = workflow.split("      - name: Публикация выпуска", 1)[1]
        self.assertIn("steps.packaging.outcome == 'success'", step)
        self.assertIn("steps.update.outcome == 'success'", step)
        self.assertIn("github.ref == 'refs/heads/main'", step)
        self.assertIn('$(git rev-parse HEAD)" != "$GITHUB_SHA"', step)
        self.assertIn("--target \"$GITHUB_SHA\" --verify-tag --draft", step)
        self.assertLess(step.index('python "$GUARD" absent'), step.index("gh api --method POST"))
        self.assertLess(step.index("gh api --method POST"), step.index("gh release create"))
        self.assertLess(step.index('RELEASE_ID=$(python "$GUARD" draft'), step.index("gh api --method PATCH"))
        self.assertIn('read_tag\n          assert_main\n          gh api --method PATCH', step)
        self.assertIn('releases/latest', step)
        self.assertNotIn("--clobber", step)
        self.assertNotIn("gh release delete", step)
        self.assertNotIn("--method DELETE", step)


if __name__ == "__main__":
    unittest.main()
