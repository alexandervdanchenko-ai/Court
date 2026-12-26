import unittest
from pathlib import Path
from commercial_release_contract import *

PERSONAL={"id":123,"tag_name":"v0.69.3-build219","draft":False,"prerelease":False,
          "assets":[{"name":"CourtMonitor.exe"},{"name":"CourtMonitorSetup.exe"}]}

class Contract(unittest.TestCase):
    def plan(self, **changes):
        args=dict(ref=COMMERCIAL_REF,sha="a"*40,version="0.69.3",build=65212,
                  commercial_build=True,channel=CHANNEL,manifest_url="https://updates.example.com/latest.json",
                  assets=[ASSET],known_tags=["v0.69.3-build219"],personal_latest=PERSONAL)
        args.update(changes)
        return release_intent(**args)

    def test_workflow_no_automatic_trigger_or_publisher(self):
        workflow=(Path(__file__).resolve().parents[1]/'workflows'/'build.yml').read_text(encoding='utf-8-sig')
        self.assertIn('workflow_dispatch:',workflow)
        self.assertIn('contents: read',workflow)
        for forbidden in ('push:', 'pull_request:', 'schedule:', 'contents: write', 'gh release', 'GH_TOKEN', 'upload-artifact', 'actions/checkout'):
            self.assertNotIn(forbidden,workflow)

    def test_namespace(self):
        p=self.plan()
        self.assertEqual(p["tag"],"commercial-windows-v0.69.3-build65212")
        self.assertIsNone(PERSONAL_TAG.fullmatch(p["tag"]))
        self.assertEqual(p["draft"]["make_latest"],"false")
        self.assertEqual(p["publish"]["make_latest"],"false")
        self.assertNotIn(p["asset"],PERSONAL_ASSETS)
        self.assertEqual(p["draft"]["target_commitish"],"a"*40)

    def test_wrong_branch(self):
        for ref in ("refs/heads/main","refs/tags/commercial-windows-v0.69.3-build65212","refs/pull/42/merge",""):
            with self.subTest(ref=ref),self.assertRaises(ValueError):
                self.plan(ref=ref)

    def test_identity(self):
        for changes in ({"commercial_build":False},{"commercial_build":1},{"channel":"personal"},
                        {"sha":"a"*39},{"build":True},{"build":0},{"version":"00.1.0"}):
            with self.subTest(changes=changes),self.assertRaises(ValueError): self.plan(**changes)

    def test_asset_isolation(self):
        for assets in ([],["CourtMonitor.exe"],["CourtMonitorSetup.exe"],["CourtMonitor-win64.zip"],
                       [ASSET,"CourtMonitor.exe"],[ASSET,ASSET]):
            with self.subTest(assets=assets),self.assertRaises(ValueError):self.plan(assets=assets)

    def test_update_origin(self):
        for url in ("http://updates.example.com/latest.json","https://updates.example.invalid/latest.json",
                    "https://api.github.com/repos/a/b/releases/latest","https://github.com/a/b",
                    "https://user:pass@updates.example.com/latest.json",
                    "https://updates.example.com/latest.json?q=1","https://updates.example.com/"):
            with self.subTest(url=url),self.assertRaises(ValueError):self.plan(manifest_url=url)

    def test_existing_tag(self):
        with self.assertRaises(ValueError):self.plan(known_tags=["v0.69.3-build219",self.plan()["tag"]])

    def test_incomplete_inventory(self):
        with self.assertRaises(ValueError):self.plan(known_tags=[])

    def test_missing_personal_latest(self):
        with self.assertRaises(ValueError):self.plan(personal_latest={})

    def test_latest_readback(self):
        ensure_latest_unchanged(PERSONAL,dict(PERSONAL))
        for change in ({"id":124},{"tag_name":"commercial-windows-v0.69.3-build65212"},
                       {"draft":True},{"assets":[{"name":ASSET}]}):
            with self.subTest(change=change),self.assertRaises(ValueError):
                ensure_latest_unchanged(PERSONAL,dict(PERSONAL,**change))

if __name__=="__main__":unittest.main()
