"""Synthetic tzdata packaging regression; never launches an executable."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType
from unittest.mock import patch
import unittest

from tools.packaging.check_tzdata import verify_artifact, reference_files, PINNED_VERSION


class TimezonePackagingTests(unittest.TestCase):
    def test_calendar_on_system_without_iana_database(self):
        env = dict(os.environ, PYTHONTZPATH="")
        code = """
import zoneinfo
from datetime import datetime, timedelta
assert not zoneinfo.TZPATH
for zone, expected in {
    "Europe/Moscow": (3,3), "America/New_York": (-5,-4),
    "Asia/Vladivostok": (10,10), "Europe/Berlin": (1,2),
}.items():
    tz=zoneinfo.ZoneInfo(zone)
    assert tuple(datetime(2026,m,15,12,tzinfo=tz).utcoffset() for m in (1,7)) == tuple(timedelta(hours=h) for h in expected)
assert zoneinfo.ZoneInfo("Pacific/Chatham")
"""
        subprocess.run([sys.executable, "-c", code], env=env, check=True,
                       capture_output=True, timeout=30)

    def test_onedir_guard_checks_all_zones_and_metadata(self):
        expected, names=reference_files()
        self.assertGreater(len(names),500)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for name,data in expected.items():
                dest=root/"_internal"/Path(name)
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(data)
            self.assertEqual(verify_artifact(root),len(names))
            # Corrupt an arbitrary zone outside the semantic sample, with
            # preserved size and TZif prefix: sample-only validation would pass.
            rel="tzdata/zoneinfo/Pacific/Chatham"
            dest=root/"_internal"/rel
            data=expected[rel]
            dest.write_bytes(data[:-1]+bytes([data[-1]^1]))
            with self.assertRaises(ValueError):verify_artifact(root)
            dest.unlink()
            with self.assertRaises(FileNotFoundError):verify_artifact(root)
            dest.write_bytes(data)
            index=root/"_internal"/"tzdata/zones"
            index.unlink()
            with self.assertRaises(FileNotFoundError):verify_artifact(root)
            index.write_bytes(expected["tzdata/zones"])
            metadata=root/"_internal"/"tzdata/zoneinfo/tzdata.zi"
            metadata.write_bytes(b"corrupt")
            with self.assertRaises(ValueError):verify_artifact(root)

    def test_onefile_adapter_checks_all_data_and_rejects_duplicate_path(self):
        expected,names=reference_files()
        raw={name.replace("/","\\"):name for name in expected}
        class Archive:
            toc=dict.fromkeys(raw)
            def extract(self,name):return expected[raw[name]]
        readers=ModuleType("PyInstaller.archive.readers")
        readers.CArchiveReader=lambda path:Archive()
        with patch.dict(sys.modules,{"PyInstaller.archive.readers":readers}):
            self.assertEqual(verify_artifact("synthetic.exe"),len(names))
            arbitrary="tzdata\\zoneinfo\\Pacific\\Chatham"
            Archive.toc.pop(arbitrary)
            with self.assertRaises(FileNotFoundError):verify_artifact("synthetic.exe")
            Archive.toc[arbitrary]=None
            Archive.toc[arbitrary.replace("\\","/")]=None
            with self.assertRaises(ValueError):verify_artifact("synthetic.exe")

    def test_reference_version_fails_closed(self):
        with patch("tzdata.__version__","0.0"):
            with self.assertRaises(ValueError):reference_files()

    def test_pins_and_both_build_checks_present_before_packaging(self):
        root=Path(__file__).resolve().parents[1]
        req=(root/"requirements.txt").read_text(encoding="utf-8")
        lock=(root/"tools/perf/requirements-perf.lock").read_text(encoding="utf-8")
        wf=(root/".github/workflows/build.yml").read_text(encoding="utf-8")
        self.assertEqual(req.splitlines().count("tzdata=="+PINNED_VERSION),1)
        self.assertIn("tzdata=="+PINNED_VERSION,lock)
        self.assertIn("sha256:0a10eec6e13ef16b627fabed9a5f2ba61a62b1c67f327305f4e7e412a70b4aec",lock)
        self.assertIn("sha256:85d2cd9c09f81f0bb29db27759fc83af4f1e620efb814f8c5bf8b4cc4feece6d",lock)
        commands=[line for line in wf.splitlines() if "pyinstaller --noconfirm" in line]
        self.assertEqual(len(commands),2)
        self.assertTrue(all("--collect-all tzdata" in line for line in commands))
        onefile=wf.index("check_tzdata.py dist/CourtMonitor.exe")
        onedir=wf.index('check_tzdata.py "dist/onedir/CourtMonitor-$VID"')
        self.assertLess(wf.index("--onefile --windowed"),onefile)
        self.assertLess(onefile,wf.index("--onedir --windowed"))
        self.assertLess(wf.index("--onedir --windowed"),onedir)
        self.assertLess(onedir,wf.index("make_package.py --onedir"))


if __name__=="__main__":
    unittest.main()
