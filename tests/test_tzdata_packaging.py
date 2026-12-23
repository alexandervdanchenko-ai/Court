"""Regression: Windows-style empty TZPATH and actual bundled data."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from importlib.resources import files
import unittest

from tools.packaging.check_tzdata import verify_artifact, ZONES


class TimezonePackagingTests(unittest.TestCase):
    def test_calendar_on_system_without_iana_database(self):
        # A fresh interpreter avoids global TZPATH/cache side effects.
        env = dict(os.environ, PYTHONTZPATH="")
        code = """
import zoneinfo
from datetime import datetime, timedelta
assert not zoneinfo.TZPATH
moscow = zoneinfo.ZoneInfo("Europe/Moscow")
assert datetime(2026, 12, 23, tzinfo=moscow).utcoffset() == timedelta(hours=3)
ny = zoneinfo.ZoneInfo("America/New_York")
assert datetime(2026, 1, 15, tzinfo=ny).utcoffset() == timedelta(hours=-5)
assert datetime(2026, 7, 15, tzinfo=ny).utcoffset() == timedelta(hours=-4)
"""
        subprocess.run([sys.executable, "-c", code], env=env, check=True,
                       capture_output=True, timeout=30)

    def test_onedir_guard_rejects_missing_or_corrupted_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for zone in ZONES:
                dest = root / "_internal" / "tzdata" / "zoneinfo" / zone
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(files("tzdata.zoneinfo").joinpath(*zone.split("/")).read_bytes())
            self.assertEqual(verify_artifact(root), len(ZONES))
            moscow = root / "_internal" / "tzdata" / "zoneinfo" / "Europe/Moscow"
            moscow.write_bytes(b"corrupt")
            with self.assertRaises(ValueError):
                verify_artifact(root)
            moscow.unlink()
            with self.assertRaises(FileNotFoundError):
                verify_artifact(root)

    def test_onefile_guard_reads_archive_data_without_launch(self):
        # Exercise the reader adapter without a Windows executable. CI checks the real
        # PyInstaller CArchiveReader/exe before releasing its onefile artifact.
        from types import ModuleType
        from unittest.mock import patch
        name_map = {"tzdata\\zoneinfo\\" + zone.replace("/", "\\"): zone for zone in ZONES}
        class Archive:
            toc = dict.fromkeys(name_map)
            def extract(self, name):
                return files("tzdata.zoneinfo").joinpath(*name_map[name].split("/")).read_bytes()
        readers = ModuleType("PyInstaller.archive.readers")
        readers.CArchiveReader = lambda path: Archive()
        with patch.dict(sys.modules, {"PyInstaller.archive.readers": readers}):
            self.assertEqual(verify_artifact("synthetic.exe"), len(ZONES))
