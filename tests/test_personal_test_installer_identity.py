"""Synthetic product manifest/installer/launcher isolation contract (no native compile)."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from courtmon import layout, personal_test_scope as S, personal_test_config as CONFIG
from tools.packaging import make_package

ROOT=Path(__file__).resolve().parents[1]
VID="1-b1"

class PersonalTestInstallerIdentityTests(unittest.TestCase):
    def manifest(self, root, *, test=False):
        vid=root/VID;vid.mkdir(parents=True)
        name = f"CourtMonitorPersonalTest-{VID}.exe" if test else f"CourtMonitor-{VID}.exe"
        launcher = "launcher/" + (S.TEST_LAUNCHER if test else "CourtMonitor.exe")
        files = {}
        for rel in (name,launcher):
            path=vid/rel;path.parent.mkdir(parents=True,exist_ok=True)
            data=("synthetic "+rel).encode()
            path.write_bytes(data)
            files[rel]=[len(data),hashlib.sha256(data).hexdigest()]
        m={"schema":1,"app":S.TEST_MANIFEST_PRODUCT if test else "CourtMonitor",
           "version":"1","build":1,"vid":VID,"exe":name,"launcher":launcher,"files":files}
        if test:m["edition"]=S.TEST_MANIFEST_EDITION
        (vid/layout.MANIFEST).write_text(json.dumps(m),encoding="utf-8")
        return vid,m

    def test_exact_cross_edition_manifest_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); stable,legacy=self.manifest(root/"stable"); test,testmeta=self.manifest(root/"test",test=True)
            self.assertEqual([],layout.verify(stable))
            self.assertTrue(layout.verify(test))
            self.assertEqual({"app":"CourtMonitor"},layout.manifest_identity())
            with patch.object(CONFIG,"PERSONAL_TEST_BUILD",True):
                self.assertEqual({"app":S.TEST_MANIFEST_PRODUCT,"edition":S.TEST_MANIFEST_EDITION},
                                 layout.manifest_identity())
                self.assertEqual([],layout.verify(test))
                self.assertTrue(layout.verify(stable))
                testmeta["edition"]="personal"
                (test/layout.MANIFEST).write_text(json.dumps(testmeta))
                self.assertTrue(layout.verify(test))

    def test_test_manifest_requires_exact_launcher_and_reparse_free_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); folder,m=self.manifest(root,test=True)
            with patch.object(CONFIG,"PERSONAL_TEST_BUILD",True):
                launcher=m["launcher"];m["launcher"]="launcher/CourtMonitor.exe"
                (folder/layout.MANIFEST).write_text(json.dumps(m))
                self.assertTrue(layout.verify(folder))
                m["launcher"]=launcher;(folder/layout.MANIFEST).write_text(json.dumps(m))
                file=folder/m["exe"];other=root/"outside";other.write_bytes(file.read_bytes());file.unlink()
                try:
                    file.symlink_to(other)
                except (OSError,NotImplementedError):
                    self.skipTest("symlink unsupported")
                self.assertTrue(layout.verify(folder))
                self.assertTrue(other.is_file())

    def test_stable_manifest_legacy_missing_product_remains_compatible(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder,m=self.manifest(Path(tmp))
            del m["app"];(folder/layout.MANIFEST).write_text(json.dumps(m))
            self.assertEqual([],layout.verify(folder))

    def test_package_and_all_mutation_paths_refused_before_touching_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); stable=root/"stable";stable.mkdir();marker=stable/"marker";marker.write_text("unchanged")
            with patch.object(CONFIG,"PERSONAL_TEST_BUILD",True):
                for operation in (lambda:layout.make_manifest(stable,"1",1,"fixture.exe"),
                    lambda:layout.write_pointer(stable,VID),lambda:layout.switch(stable,VID),
                    lambda:layout.install_package(stable/"missing.zip",root=stable),
                    lambda:layout.update_launcher(stable,stable), lambda:layout.repair_launcher(stable),
                    lambda:layout.prune(stable),lambda:layout.rollback(stable),layout.hold_version,layout.startup_guard):
                    with self.assertRaises(S.PersonalTestScopeError):
                        operation()
                with self.assertRaises(SystemExit):
                    make_package.build(stable,stable/"fixture.exe","1",1,stable)
            self.assertEqual("unchanged",marker.read_text())
            self.assertEqual([marker],list(stable.iterdir()))

    def test_test_pointer_reads_only_own_exact_root_and_current_previous(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); own=root/"test";own.mkdir();stable=root/"stable";stable.mkdir()
            (stable/"current").write_text(f"versions\\{VID}\\CourtMonitor-{VID}.exe")
            with patch.object(CONFIG,"PERSONAL_TEST_BUILD",True),patch.object(S,"test_install_root",return_value=own):
                (own/"current").write_text(layout.pointer_text(VID))
                self.assertEqual(VID,layout.read_pointer(own))
                self.assertIsNone(layout.read_pointer(stable))
                self.assertIsNone(layout.read_pointer(own,"../stable/current"))
                self.assertTrue((stable/"current").is_file())

    def test_inno_source_has_distinct_fixed_identity_and_two_hard_gates(self):
        src=(ROOT/"installer"/"CourtMonitorPersonalTest.iss").read_text(encoding="utf-8")
        self.assertIn("#error Personal test installer isolation is incomplete",src)
        self.assertIn("AppId={"+S.TEST_APP_ID+"}",src)
        self.assertIn('TestAUMID "'+S.TEST_AUMID+'"',src)
        self.assertIn('TestAppName "'+S.TEST_LABEL+'"',src)
        self.assertIn('TestExeName "'+S.TEST_LAUNCHER+'"',src)
        self.assertIn("DefaultDirName={localappdata}\\CourtMonitor-personal-test\\app",src)
        self.assertIn("UsePreviousAppDir=no",src);self.assertIn("PrivilegesRequired=lowest",src)
        self.assertIn("OutputBaseFilename=CourtMonitorPersonalTestSetup",src)
        self.assertEqual(2,src.count("Result := False;"))
        for forbidden in ("[Run]","[UninstallRun]","[Registry]","[UninstallDelete]","{autodesktop}",
                          "--after-install","--before-uninstall","RetargetAutostart","DelTree("):
            self.assertNotIn(forbidden,src)
        self.assertIn("function InitializeSetup()",src);self.assertIn("function InitializeUninstall()",src)

    def test_launcher_source_default_unchanged_and_test_blocked(self):
        shared=(ROOT/"launcher"/"launcher.c").read_text(encoding="utf-8")
        test=(ROOT/"launcher"/"personal_test_launcher.c").read_text(encoding="utf-8")
        self.assertIn("#define COURTMON_PERSONAL_TEST_BUILD 1",test)
        self.assertIn('#include "launcher.c"',test)
        self.assertIn('#error Personal test launcher isolation is incomplete',shared)
        self.assertIn('#define CM_VERSION_PREFIX L"CourtMonitorPersonalTest-"',shared)
        self.assertIn('#define CM_VERSION_PREFIX L"CourtMonitor-"',shared)
        self.assertLess(shared.index("return EXIT_TEST_BLOCKED;"),shared.index("g_heap = GetProcessHeap();"))
        self.assertIn("lower(v) != lower(rel[start + i])",shared)

if __name__=="__main__":
    unittest.main()
