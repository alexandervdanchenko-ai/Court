"""Offline fixture tests; no network, real keys, executable or server."""
import dataclasses
import hashlib
from html.parser import HTMLParser
from pathlib import Path
import unittest
from stable_public_installer import *

BINARY = b"synthetic fixture only: not executable"
HEX = "ab" * 32

def fixture(build=65215):
    artifact = artifact_path(build)
    receipt = ReleaseReceipt(
        build, "cd" * 20, HEX, CHANNEL, build, HEX, HEX,
        hashlib.sha256(BINARY).hexdigest(), len(BINARY),
        "verified_trusted_authenticode", True, True, True, True,
    )
    readback = Readback(artifact, len(BINARY), digest(BINARY), True)
    parent = ParentReview(REQUIRED_PARENT_HEADERS, True, 0, True, True, "absent")
    return receipt, readback, parent

def plan(build=65215, **kw):
    return prepare(*fixture(build), accepted_current_build=build, approved=True, **kw)

class TestContract(unittest.TestCase):
    def assert_rejects_receipt(self, **kw):
        r,b,p=fixture()
        with self.assertRaises(ValueError):
            prepare(dataclasses.replace(r, **kw), b, p, accepted_current_build=65215, approved=True)

    def test_default_no_fragment(self):
        self.assertIsNone(prepare(None, None, None, accepted_current_build=None))
        self.assertEqual(model_request("GET", ROUTE, None), (404, False))

    def test_exact_public_candidate(self):
        c=plan()
        f=c.fragment.decode()
        self.assertEqual(f.count("location = "), 1)
        self.assertIn(f"location = {ROUTE}", f)
        self.assertIn("alias "+artifact_path(c.build)+";", f)
        self.assertNotIn("/srv/courtmon-commercial-distribution", f)
        self.assertNotIn("/updates/",f)
        self.assertNotIn("/packages/",f)
        self.assertNotIn("/account",f)
        self.assertNotIn("add_header",f)
        self.assertNotIn("allow all",f)
        self.assertIn("autoindex off;",f)
        self.assertIn("disable_symlinks on;",f)
        self.assertIn("max_ranges 0;",f)
        self.assertIn("etag off;",f)
        self.assertIn("open_file_cache off;",f)
        self.assertFalse(c.replace_existing_exact_location)

    def test_request_methods(self):
        c=plan()
        self.assertEqual(model_request("GET",ROUTE,c),(200,True))
        self.assertEqual(model_request("HEAD",ROUTE,c),(200,False))
        for method in ("POST","PUT","DELETE","OPTIONS","PATCH","TRACE"):
            self.assertEqual(model_request(method,ROUTE,c),(405,False))
        self.assertIn("^(GET|HEAD)$",c.fragment.decode())

    def test_only_literal_alias(self):
        c=plan()
        for bad in (ROUTE+"/",ROUTE+"?build=65213",ROUTE.replace("Setup.exe","Setup-b65214.exe"),
                    ROUTE.replace("/installers/","/installers/../installers/"),
                    ROUTE.replace("Setup.exe","%53etup.exe"),"/commercial/windows-x64/installers/",
                    "/account","/commercial/windows-x64/packages/b65215/CourtMonitor-commercial-win64.zip"):
            self.assertEqual(model_request("GET",bad,c),(404,False))
        self.assertIn("$request_uri != "+ROUTE,c.fragment.decode())

    def test_no_old_candidates(self):
        for build in (65213,65214,65536,True):
            with self.assertRaises(ValueError):
                artifact_path(build)
        r,b,p=fixture()
        with self.assertRaises(ValueError):
            prepare(r,b,p,accepted_current_build=65216,approved=True)

    def test_gates_not_interchangeable(self):
        for changes in ({"publisher_evidence":"explicitly_accepted_closed_test_unsigned"},
                        {"native_acceptance":False},{"signed_manifest_verified":False},
                        {"owner_public_approval":False},{"registration_trial_ready":False}):
            self.assert_rejects_receipt(**changes)

    def test_signed_generation_mismatch(self):
        self.assert_rejects_receipt(manifest_build=65214)
        self.assert_rejects_receipt(channel="personal")
        self.assert_rejects_receipt(signed_manifest_sha256="wrong")
        self.assert_rejects_receipt(source_commit="not-commit")

    def test_no_alias_to_staged_or_corrupt_file(self):
        r,b,p=fixture()
        for changes in ({"path":"/srv/courtmon-commercial-distribution/windows-x64/installers/CourtMonitor-Commercial-Setup-b65215.exe"},
                        {"regular_no_symlink_root_controlled":False},{"size":b.size+1},{"sha256":digest(b"changed")}):
            with self.assertRaises(ValueError):
                prepare(r,dataclasses.replace(b,**changes),p,accepted_current_build=65215,approved=True)

    def test_parent_review_fail_closed(self):
        r,b,p=fixture()
        for changes in ({"headers":frozenset({"Cache-Control"})},{"cache_no_store_for_alias":False},
                        {"account_update_acl_unchanged":False},{"public_static_access_inherited":False},
                        {"exact_installer_location_count":2},{"existing_installer_state":"unknown"},
                        {"exact_installer_location_count":1,"existing_installer_state":"absent"}):
            with self.assertRaises(ValueError):
                prepare(r,b,dataclasses.replace(p,**changes),accepted_current_build=65215,approved=True)

    def test_exact_existing_route_is_replacement_not_duplicate(self):
        r,b,p=fixture()
        for state in ("owner_private_exact","public_exact"):
            c=prepare(r,b,dataclasses.replace(p,exact_installer_location_count=1,existing_installer_state=state),
                      accepted_current_build=65215,approved=True)
            self.assertTrue(c.replace_existing_exact_location)
            self.assertEqual(c.fragment.count(b"location = "),1)

    def test_cutover_and_rollback_model(self):
        one=plan()
        r,b,p=fixture(65216)
        two=prepare(r,b,dataclasses.replace(p,exact_installer_location_count=1,existing_installer_state="public_exact"),
                    accepted_current_build=65216,approved=True)
        self.assertIs(planned_generation(None,one,expected_current_sha=None),one)
        self.assertIs(planned_generation(one,two,expected_current_sha=digest(one.fragment)),two)
        self.assertNotEqual(one.artifact,two.artifact)
        with self.assertRaises(ValueError):
            planned_generation(one,two,expected_current_sha=HEX)
        with self.assertRaises(ValueError):
            planned_generation(two,one,expected_current_sha=digest(two.fragment))
        with self.assertRaises(ValueError):
            planned_rollback(two,one,expected_current_sha=digest(two.fragment),accepted_previous_sha=digest(one.fragment))
        with self.assertRaises(ValueError):
            planned_rollback(two,one,expected_current_sha=digest(two.fragment),accepted_previous_sha=HEX,approved=True)
        self.assertIs(planned_rollback(two,one,expected_current_sha=digest(two.fragment),
                                      accepted_previous_sha=digest(one.fragment),approved=True),one)
        self.assertIsNone(planned_rollback(one,None,expected_current_sha=digest(one.fragment),
                                          accepted_previous_sha=None,approved=True))

    def test_landing_remains_gated(self):
        page=(Path(__file__).resolve().parents[2]/"web"/"index.html").read_text(encoding="utf-8")
        class Links(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls=[]
            def handle_starttag(self,tag,attrs):
                if tag in ("a","form","script","iframe"):
                    self.urls.append((tag,dict(attrs)))
        parser=Links();parser.feed(page)
        self.assertTrue(any(x.get("href")=="#download" for t,x in parser.urls))
        self.assertFalse(any(t=="script" for t,x in parser.urls))
        self.assertFalse(any("commercial/windows-x64" in x.get("href","") for t,x in parser.urls))
        self.assertFalse(any(x.get("href","").lower().endswith((".exe",".zip")) for t,x in parser.urls))

if __name__=="__main__":
    unittest.main(verbosity=2)
