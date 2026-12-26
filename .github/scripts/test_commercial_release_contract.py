import copy
import unittest
from pathlib import Path
from commercial_release_contract import *

PERSONAL_TAG_FIXTURE = "v0.69.3-build219"
PERSONAL={"id":123,"tag_name":PERSONAL_TAG_FIXTURE,"draft":False,"prerelease":False,
          "author":{"login":PERSONAL_BOT},"body":"fixture",
          "assets":[{"name":name,"id":aid,"size":20,"digest":"sha256:"+"1"*64,
                     "state":"uploaded","uploader":{"login":PERSONAL_BOT},
                     "url":PERSONAL_ASSET_API+str(aid),
                     "browser_download_url":PERSONAL_ASSET_WEB+PERSONAL_TAG_FIXTURE+"/"+name}
                    for aid,name in enumerate(("CourtMonitor.exe","CourtMonitorSetup.exe"),1000)]}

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
                        {"sha":"a"*39},{"build":True},{"build":0},{"build":2**31},{"version":"00.1.0"}):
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

    def test_full_personal_asset_snapshot(self):
        ensure_latest_unchanged(PERSONAL, {**PERSONAL, "assets": list(reversed(PERSONAL["assets"]))})
        ensure_latest_unchanged(PERSONAL, {**PERSONAL, "download_count": 123})
        for field,value in (("digest","sha256:"+"2"*64),("size",21),
                            ("uploader",{"login":"fixture"}),("state","new"),
                            ("id",2000),("url",PERSONAL_ASSET_API+"2000")):
            after=copy.deepcopy(PERSONAL);after["assets"][0][field]=value
            if field=="id":
                after["assets"][0]["url"]=PERSONAL_ASSET_API+str(value)
            with self.subTest(field=field),self.assertRaises(ValueError):
                ensure_latest_unchanged(PERSONAL,after)
        for changes in ({"body":"changed"},{"author":{"login":"fixture"}},{"body":1}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                ensure_latest_unchanged(PERSONAL,{**PERSONAL,**changes})

    def test_personal_snapshot_requires_client_metadata(self):
        for field in ("id","url","browser_download_url","digest","size","uploader","state"):
            wrong=copy.deepcopy(PERSONAL);wrong["assets"][0].pop(field)
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.plan(personal_latest=wrong)
        wrong=copy.deepcopy(PERSONAL)
        wrong["assets"][1]["id"]=wrong["assets"][0]["id"]
        wrong["assets"][1]["url"]=wrong["assets"][0]["url"]
        with self.assertRaises(ValueError):self.plan(personal_latest=wrong)
        # Legacy valid onefile release remains accepted without optional assets.
        onefile={**PERSONAL,"assets":[PERSONAL["assets"][0]]}
        self.assertEqual(self.plan(personal_latest=onefile)["draft"]["make_latest"],"false")

if __name__=="__main__":unittest.main()
