"""Test same-key coordination with small signed fixtures and mocked compiler.

No subprocess, compiler, setup/launcher execution or real data.
"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools.packaging import synthetic_commercial_build as builder
from tools.packaging.synthetic_pair_build import SyntheticSigningSession, compile_pair, require_pair_numbers
from courtmon import signed_updates as signed

COMMIT="a"*40
TREE="b"*40


def archive(path, build):
    with zipfile.ZipFile(path, "x", compression=zipfile.ZIP_STORED) as z:
        z.writestr("fixture.txt", (str(build)*signed.MIN_ASSET)[:signed.MIN_ASSET])


class PairBuildTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.out=self.root/"pair"
        self.sessions=[]

    def fake_compile(self, root, dest, commit, tree, deps, vcvars, iscc,
                     build, expected_tree, *, package_only, signing_session):
        self.assertTrue(package_only)
        self.sessions.append(signing_session)
        runtime=dest/"runtime"; runtime.mkdir(parents=True)
        (runtime/"synthetic-license-public.pem").write_bytes(signing_session.license_public)
        (runtime/"synthetic-update-public.pem").write_bytes(signing_session.update_public)
        package=dest/"source/dist/package/CourtMonitor-win64.zip"
        package.parent.mkdir(parents=True)
        archive(package,build)
        envelope=package.with_name("synthetic-manifest.json")
        signing_session.sign_manifest(package,None,"0.69.3",build,envelope,package_only=True)
        setup=dest/"source/installer_out"/("CourtMonitorCommercialSetup-synthetic-"+commit[:8]+".exe")
        setup.parent.mkdir()
        setup.write_bytes(b"fixture, not executable")
        return {"source":commit, "source_tree":expected_tree, "build":build, "version":"0.69.3",
                "synthetic_only":True,"installed_or_launched":False,"native_install_acceptance":False,
                "setup_sha256":builder.sha_file(setup),"package_sha256":builder.sha_file(package),
                "manifest_sha256":builder.sha_file(envelope),"manifest_format":signed.PACKAGE_ONLY_FORMAT}

    def call(self, base=65213, next=65214, compiler=None):
        with patch.object(builder,"check_paths"), patch.object(builder,"compile_only",side_effect=compiler or self.fake_compile), \
             patch("subprocess.Popen",side_effect=AssertionError("no process")), \
             patch("socket.socket.connect",side_effect=AssertionError("no network")):
            return compile_pair(self.root,self.out,COMMIT,{}, {},self.root/"vcvars64.bat",
                                self.root/"ISCC.exe",base,next,TREE)

    def test_pair_uses_one_session_and_reports_only_public_metadata(self):
        evidence=self.call()
        self.assertEqual(len(self.sessions),2)
        self.assertIs(self.sessions[0],self.sessions[1])
        self.assertEqual(evidence["base"],"0.69.3-b65213")
        self.assertEqual(evidence["successor"],"0.69.3-b65214")
        self.assertFalse(evidence["private_key_serialized"])
        self.assertFalse(evidence["native_install_acceptance"])
        files=[p for p in self.out.rglob("*") if p.is_file()]
        self.assertEqual(len(files),11) # 5 per build and one pair report
        self.assertTrue(all("private" not in p.name for p in files))
        self.assertEqual(json.loads((self.out/"pair-report.json").read_text()),evidence)

    def test_new_independent_session_is_not_same_key(self):
        a,b=SyntheticSigningSession(),SyntheticSigningSession()
        self.assertNotEqual(a.update_public,b.update_public)
        self.assertNotEqual(a.license_public,a.update_public)

    def test_bad_order_never_compiles(self):
        for base,next in ((65213,65213),(65214,65213),(0,1),(True,2),(65534,65536)):
            with self.subTest(base=base,next=next),self.assertRaises(ValueError):
                self.call(base,next)
        self.assertFalse(self.out.exists());self.assertEqual(self.sessions,[])

    def test_compile_failure_has_no_pair_report(self):
        def fail_second(*args,**kw):
            if args[7]==65214:
                raise RuntimeError("fixture failure")
            return self.fake_compile(*args,**kw)
        with self.assertRaises(RuntimeError):self.call(compiler=fail_second)
        self.assertFalse((self.out/"pair-report.json").exists())

    def test_wrong_report_digest_rejected(self):
        def bad(*args,**kw):
            report=self.fake_compile(*args,**kw);report["package_sha256"]="0"*64;return report
        with self.assertRaises(ValueError):self.call(compiler=bad)
        self.assertFalse((self.out/"pair-report.json").exists())

    def test_legacy_single_manifest_uses_in_memory_signer(self):
        package=self.root/"legacy.zip";archive(package,65213)
        exe=self.root/"fixture.exe";exe.write_bytes(b"MZ"+b"x"*(signed.MIN_ASSET-2))
        envelope=self.root/"legacy.json"
        session=SyntheticSigningSession()
        session.sign_manifest(package,exe,"0.69.3",65213,envelope,package_only=False)
        from datetime import datetime,timezone
        p=signed.verify_manifest(envelope.read_bytes(),session.update_public,
                                 "https://updates.example.invalid/latest.json",0,now=datetime.now(timezone.utc))
        self.assertEqual(p["format"],signed.FORMAT)
        self.assertEqual(set(p["assets"]),{"package","exe"})
        self.assertEqual(sorted(x.name for x in self.root.iterdir()),["fixture.exe","legacy.json","legacy.zip"])

    def test_signing_does_not_overwrite_existing_envelope(self):
        package=self.root/"test.zip";archive(package,65213)
        envelope=self.root/"manifest.json";envelope.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            SyntheticSigningSession().sign_manifest(package,None,"0.69.3",65213,envelope,package_only=True)
        self.assertEqual(envelope.read_bytes(),b"existing")

    def test_explicit_pair_cli_requires_zip_and_compile(self):
        argv=["--source-root","source","--build-root","build",
              "--vcvars64","vcvars64.bat","--iscc","ISCC.exe","--expected-commit",COMMIT,
              "--build-number","65213","--pair-next-build","65214"]
        for flags in ([],["--compile"],["--package-only"]):
            with patch.object(builder,"preflight") as preflight:
                self.assertEqual(builder.main(argv+flags),2);preflight.assert_not_called()
        with patch.object(builder,"preflight",return_value=({},{})), \
             patch("tools.packaging.synthetic_pair_build.compile_pair") as pair:
            self.assertEqual(builder.main(argv+["--compile","--package-only","--expected-tree",TREE,"--inventory","inventory.json"]),0)
            pair.assert_called_once()

if __name__=="__main__":unittest.main()
