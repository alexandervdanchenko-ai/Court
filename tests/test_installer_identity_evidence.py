"""Pure synthetic evidence cases; no OS observation or installer execution."""
import copy
import json
import unittest

from tools.packaging import installer_identity_evidence as h


def file(path, ch, size=17):
    return {"path":path,"sha256":ch*64,"bytes":size}

def personal():
    return {
        "root":h.PERSONAL_ROOT,"root_present":True,"reparse":False,
        "registrations":[{"scope":"HKCU","key":h.PERSONAL_KEY,
                          "display_name":h.PERSONAL_NAME,"location":h.PERSONAL_ROOT}],
        "start_links":[{"name":h.PERSONAL_NAME+".lnk",
                        "target":h.PERSONAL_ROOT+r"\CourtMonitor.exe","aumid":h.PERSONAL_AUMID}],
        "desktop_links":[{"name":h.PERSONAL_NAME+".lnk",
                          "target":h.PERSONAL_ROOT+r"\CourtMonitor.exe","aumid":h.PERSONAL_AUMID}],
        "run":{"CourtMonitor":'"'+h.PERSONAL_ROOT+r'\CourtMonitor.exe" --minimized'},
        "sentinels":[file("CourtMonitor.exe","1"),file("current","2"),file("fixture-data.sqlite","3")],
        "claude_fixture_sha256":"4"*64,
    }

def commercial(phase):
    installed=phase=="installed"
    return {
        "root":h.COMMERCIAL_ROOT,"root_present":phase!="before","reparse":False,
        "registrations":[{"scope":"HKCU","key":h.COMMERCIAL_KEY,
                          "display_name":h.COMMERCIAL_NAME,"location":h.COMMERCIAL_ROOT}] if installed else [],
        "start_links":[{"name":h.COMMERCIAL_NAME+".lnk",
                        "target":h.COMMERCIAL_ROOT+r"\CourtMonitor.exe","aumid":h.COMMERCIAL_AUMID}] if installed else [],
        "desktop_links":[],"run":{},"launcher_sha256":h.ARTIFACT["launcher_sha256"] if installed else None,
        "current":("versions\\"+h.VID+r"\CourtMonitor-"+h.VID+".exe") if installed else None,
        "previous":None,"versions":[h.VID] if installed else [],
        "trusted_versions":[h.VID] if installed else [],
        "package_sha256":h.ARTIFACT["package_sha256"] if installed else None,
        "manifest_sha256":h.ARTIFACT["manifest_sha256"] if installed else None,
        "runtime_extra":[],
        "data_sentinels":[] if phase=="before" else [file("fixture-data.sqlite","5")],
    }

def fixture():
    return {
        "schema":h.SCHEMA,"artifact":copy.deepcopy(h.ARTIFACT),
        "environment":{"disposable_windows_x64":True,"external_network_off":True,
                       "no_real_account_or_data":True,"operator_authorized":True,
                       "fresh_commercial_root":True,"started_utc":"2026-12-26T01:00:00Z",
                       "finished_utc":"2026-12-26T01:30:00Z"},
        "phases":{p:{"personal":personal(),"commercial":commercial(p)}
                  for p in ("before","installed","uninstalled")},
        "refusals":[{"scenario":s,"exit_nonzero":True,"before_digest":"a"*64,"after_digest":"a"*64}
                    for s in h.REFUSALS],
    }

class InstallerIdentityTests(unittest.TestCase):
    def assert_rejected(self, edit):
        r=fixture();edit(r)
        with self.assertRaises(h.EvidenceError):h.validate(r)

    def test_pure_fixture_consistent_not_os_proof(self):
        r=fixture()
        self.assertEqual(h.validate(r),"synthetic_evidence_consistent_not_os_proof")
        self.assertEqual(h.parse_and_validate(json.dumps(r).encode()),"synthetic_evidence_consistent_not_os_proof")

    def test_artifact_hash_and_build_are_exact(self):
        for k,v in (("setup_sha256","f"*64),("build",65211),("synthetic_only",1),("authenticode_present",0)):
            self.assert_rejected(lambda r:r["artifact"].__setitem__(k,v))

    def test_disposable_flags_explicit_true(self):
        for k in ("disposable_windows_x64","external_network_off","no_real_account_or_data",
                  "operator_authorized","fresh_commercial_root"):
            for v in (False,1,"true"):
                self.assert_rejected(lambda r:r["environment"].__setitem__(k,v))

    def test_expired_or_reversed_time_rejected(self):
        for k,v in (("started_utc","2026-12-25T21:57:08Z"),("finished_utc","2026-12-26T21:57:10Z"),
                    ("finished_utc","2026-12-26T00:00:00Z"),("started_utc","2026-12-26")):
            self.assert_rejected(lambda r:r["environment"].__setitem__(k,v))

    def test_existing_commercial_before_refused(self):
        self.assert_rejected(lambda r:r["phases"]["before"]["commercial"].__setitem__("root_present",True))

    def test_registration_collision_or_duplicate(self):
        self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"]["registrations"][0].__setitem__("key",h.PERSONAL_KEY))
        self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"]["registrations"].append(
            copy.deepcopy(r["phases"]["installed"]["commercial"]["registrations"][0])))
        self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"]["registrations"][0].__setitem__("scope","HKLM"))

    def test_wrong_root_or_reparse(self):
        self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"].__setitem__("root",h.PERSONAL_ROOT))
        self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"].__setitem__("reparse",True))

    def test_start_link_stable_launcher_and_aumid(self):
        for k,v in (("target",h.COMMERCIAL_ROOT+r"\versions\0.69.3-b65210\CourtMonitor-0.69.3-b65210.exe"),
                    ("aumid",h.PERSONAL_AUMID),("name",h.PERSONAL_NAME+".lnk")):
            self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"]["start_links"][0].__setitem__(k,v))

    def test_default_no_desktop_or_run(self):
        self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"]["desktop_links"].append({}))
        self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"]["run"].__setitem__("CourtMonitorCommercial","bad"))

    def test_version_pointer_and_archive_exact(self):
        for k,v in (("current","../other.exe"),("previous","old"),("versions",["old",h.VID]),
                    ("trusted_versions",[]),("package_sha256","a"*64),("manifest_sha256","b"*64),
                    ("launcher_sha256","0"*64),("runtime_extra",["unknown.exe"])):
            self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"].__setitem__(k,v))

    def test_personal_sentinel_changed(self):
        self.assert_rejected(lambda r:r["phases"]["installed"]["personal"]["sentinels"][2].__setitem__("sha256","6"*64))
        self.assert_rejected(lambda r:r["phases"]["uninstalled"]["personal"]["sentinels"].pop())

    def test_personal_shortcut_run_and_claude_unchanged(self):
        self.assert_rejected(lambda r:r["phases"]["installed"]["personal"]["start_links"][0].__setitem__("target",h.COMMERCIAL_ROOT+r"\CourtMonitor.exe"))
        self.assert_rejected(lambda r:r["phases"]["uninstalled"]["personal"]["run"].clear())
        self.assert_rejected(lambda r:r["phases"]["installed"]["personal"].__setitem__("claude_fixture_sha256","7"*64))

    def test_uninstall_registration_shortcut_and_runtime_removed(self):
        self.assert_rejected(lambda r:r["phases"]["uninstalled"]["commercial"]["registrations"].append({}))
        self.assert_rejected(lambda r:r["phases"]["uninstalled"]["commercial"]["start_links"].append({}))
        self.assert_rejected(lambda r:r["phases"]["uninstalled"]["commercial"].__setitem__("current","old"))
        self.assert_rejected(lambda r:r["phases"]["uninstalled"]["commercial"].__setitem__("trusted_versions",[h.VID]))

    def test_uninstall_data_survives(self):
        self.assert_rejected(lambda r:r["phases"]["uninstalled"]["commercial"]["data_sentinels"].clear())
        self.assert_rejected(lambda r:r["phases"]["uninstalled"]["commercial"]["data_sentinels"][0].__setitem__("bytes",18))

    def test_refusal_matrix_requires_no_mutation(self):
        self.assert_rejected(lambda r:r["refusals"].pop())
        self.assert_rejected(lambda r:r["refusals"][0].__setitem__("exit_nonzero",False))
        self.assert_rejected(lambda r:r["refusals"][0].__setitem__("after_digest","b"*64))
        self.assert_rejected(lambda r:r["refusals"][1].__setitem__("scenario",h.REFUSALS[0]))

    def test_reject_unknown_fields_and_aliases(self):
        self.assert_rejected(lambda r:r["phases"]["installed"]["commercial"].__setitem__("extra","ignored"))
        self.assert_rejected(lambda r:r["phases"]["before"]["personal"]["sentinels"][0].__setitem__("path","../CourtMonitor.exe"))

    def test_parser_rejects_duplicate_and_nonfinite_and_oversize(self):
        for raw in (b'{"schema":"x","schema":"y"}',b'{"x":NaN}',b'{'*100000,b'\xff'):
            with self.assertRaises(h.EvidenceError):h.parse_and_validate(raw)

if __name__=="__main__":
    unittest.main()
