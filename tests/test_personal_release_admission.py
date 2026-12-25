"""Synthetic tests of actual personal updater.latest admission; no real calls."""
from copy import deepcopy
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from courtmon import updater as U


BOT = {"login": U.PUBLISHER}
TAG = "v0.69.3-build211"


def asset(tag, name, aid):
    return {"name": name, "id": aid, "state": "uploaded", "size": 1_500_000 + aid,
            "uploader": BOT.copy(), "digest": "sha256:" + "a"*64,
            "url": f"https://api.github.com/repos/{U.REPO}/releases/assets/{aid}",
            "browser_download_url": f"https://github.com/{U.REPO}/releases/download/{tag}/{name}"}


def release(tag=TAG, names=(U.ASSET, U.PACKAGE_ASSET, "CourtMonitorSetup.exe")):
    return {"tag_name": tag, "id": 211, "draft": False, "prerelease": False,
            "author": BOT.copy(), "body": "synthetic release notes",
            "assets": [asset(tag, name, 101+i) for i,name in enumerate(names)]}


class PersonalReleaseAdmission(unittest.TestCase):
    def setUp(self):
        # No import of network stack or actual local installation state.
        self.get = Mock()
        fake_requests = SimpleNamespace(get=self.get, RequestException=RuntimeError)
        p = patch.dict(sys.modules, {"requests": fake_requests})
        p.start()
        self.addCleanup(p.stop)
        deny = patch.object(U, "_deny_personal_test_update")
        self.deny = deny.start()
        self.addCleanup(deny.stop)
        rejected = patch.object(U, "_refuse_rejected")
        self.rejected = rejected.start()
        self.addCleanup(rejected.stop)

    def wire(self, value, status=200):
        self.get.reset_mock()
        self.rejected.reset_mock()
        self.get.return_value = SimpleNamespace(status_code=status, json=Mock(return_value=value))

    def reject(self, value):
        self.wire(value)
        with self.assertRaises(U.UpdateError):
            U.latest()
        self.get.assert_called_once()
        self.rejected.assert_not_called()

    def test_existing_b211_release_shape_b215_can_check_without_downgrade(self):
        raw = release()
        self.wire(raw)
        info = U.latest("synthetic-token")
        self.assertEqual(info, {"tag": TAG, "build": 211, "version": "0.69.3",
             "notes": raw["body"], "package": {
                "asset_url": raw["assets"][1]["url"],
                "download_url": raw["assets"][1]["browser_download_url"],
                "size": raw["assets"][1]["size"], "sha256": "a"*64},
             "asset_url": raw["assets"][0]["url"],
             "download_url": raw["assets"][0]["browser_download_url"],
             "size": raw["assets"][0]["size"], "sha256": "a"*64})
        self.assertLess(info["build"], 215)  # old current still discoverable; UI only proposes newer.
        self.rejected.assert_called_once_with("0.69.3", 211)
        self.get.assert_called_once_with(U.API, headers=U._headers("synthetic-token"),
                                        timeout=(15,30), allow_redirects=False)
        self.assertFalse(U.activation_allowed())

    def test_valid_historical_onefile_can_lack_zip_or_setup(self):
        for names in ((U.ASSET,), (U.ASSET, "CourtMonitorSetup.exe"), (U.ASSET,U.PACKAGE_ASSET)):
            raw = release("v0.68.9-build100", names)
            raw["body"] = None
            self.wire(raw)
            info = U.latest()
            self.assertEqual(info["build"], 100)
            self.assertEqual(info["version"], "0.68.9")
            self.assertEqual(info["notes"], "")
            self.assertEqual(info["package"] is not None, U.PACKAGE_ASSET in names)

    def test_valid_next_personal_b216_exact_tag(self):
        raw = release("v0.69.3-build216")
        self.wire(raw)
        self.assertEqual(U.latest()["build"], 216)
        self.rejected.assert_called_once_with("0.69.3", 216)

    def test_reject_all_nonpersonal_or_ambiguous_tags(self):
        for tag in ("commercial-v0.69.3-build216", "commercial-v0.69.3-build216-personal",
                    "v0.69.3-build216-commercial", "v0.69.3-rc1-build216",
                    "prefix-v0.69.3-build216", "v1-build99", "v0.69-build216",
                    "v0.69.3-build216\n", "v0.69.3-build0", "v0.69.3-build0216",
                    "v0.69.3-build2147483648", "v0.69.3-build²", None):
            with self.subTest(tag=tag):
                raw = release()
                raw["tag_name"] = tag
                self.reject(raw)

    def test_release_state_and_provenance_must_be_explicit(self):
        for field,value in (("draft",True), ("draft",0), ("prerelease",True),
                            ("prerelease",None), ("prerelease",0), ("id",False),
                            ("id",0), ("author",None), ("author",{"login":"someone"})):
            with self.subTest(field=field,value=value):
                raw = release()
                raw[field] = value
                self.reject(raw)
        for field in ("draft","prerelease","id","author"):
            raw=release()
            del raw[field]
            self.reject(raw)

    def test_reject_duplicate_missing_or_commercial_asset_even_with_valid_exe(self):
        for names in ((U.ASSET,U.ASSET), (U.ASSET,"CourtMonitorCommercialSetup.exe"),
                      (U.ASSET,"CourtMonitorCommercial-win64.zip"), (U.ASSET,"CourtMonitor.EXE"),
                      (U.PACKAGE_ASSET,), (), (U.ASSET,U.PACKAGE_ASSET,"CourtMonitorSetup.exe","other")):
            with self.subTest(names=names):
                self.reject(release(names=names))
        raw=release()
        raw["assets"][1]["id"]=raw["assets"][0]["id"]
        self.reject(raw)

    def test_all_present_assets_must_be_uploaded_by_actions_with_full_hash(self):
        for position in range(3):
            for field,value in (("uploader",{"login":"someone"}), ("uploader",None),
                                ("state","open"), ("digest","sha256:abc"), ("digest",None),
                                ("digest","sha256:"+"z"*64), ("size",True), ("size",0),
                                ("id",False), ("id",-1)):
                with self.subTest(position=position,field=field):
                    raw=release()
                    raw["assets"][position][field]=value
                    self.reject(raw)
        # Exact hex accepted, normalized; no weak prefix-only validation.
        raw=release()
        raw["assets"][0]["digest"]="sha256:"+"AB"*32
        self.wire(raw)
        self.assertEqual(U.latest()["sha256"],"ab"*32)

    def test_asset_urls_must_match_exact_repo_tag_id_name(self):
        for field,value in (("url","https://example.invalid/asset"),
                            ("url",asset(TAG,U.ASSET,102)["url"]),
                            ("url",asset(TAG,U.ASSET,101)["url"]+"?token=x"),
                            ("browser_download_url","https://example.invalid/download"),
                            ("browser_download_url",asset("commercial-v0.69.3-build211",U.ASSET,101)["browser_download_url"]),
                            ("browser_download_url",asset(TAG,U.PACKAGE_ASSET,101)["browser_download_url"]),
                            ("browser_download_url",asset(TAG,U.ASSET,101)["browser_download_url"]+"#fragment")):
            raw=release()
            raw["assets"][0][field]=value
            self.reject(raw)

    def test_malformed_payload_or_non200_never_checks_local_rejections(self):
        for raw in (None, [], {"assets":None}, {**release(),"assets":[None]},
                    {**release(),"body": {"unexpected": True}}):
            self.reject(raw)
        self.wire(None)
        self.get.return_value.json.side_effect=ValueError("synthetic malformed")
        with self.assertRaises(U.UpdateError):
            U.latest()
        self.rejected.assert_not_called()
        for code in (301,302,307,401,403,404,429,500):
            self.wire(release(),code)
            with self.assertRaises(U.UpdateError):
                U.latest()
            self.get.return_value.json.assert_not_called()
            self.rejected.assert_not_called()

    def test_existing_rejected_version_check_not_bypassed(self):
        raw=release("v0.69.3-build216")
        self.wire(raw)
        self.rejected.side_effect=U.UpdateError("synthetic rejected")
        with self.assertRaisesRegex(U.UpdateError,"synthetic rejected"):
            U.latest()
        self.rejected.assert_called_once_with("0.69.3",216)

    def test_personal_test_scope_denial_precedes_network(self):
        self.deny.side_effect=U.UpdateError("synthetic test edition deny")
        with self.assertRaises(U.UpdateError):
            U.latest()
        self.get.assert_not_called()
        self.rejected.assert_not_called()


if __name__ == "__main__":
    unittest.main()
