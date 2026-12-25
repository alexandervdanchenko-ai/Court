"""Offline regression for the Windows SDK 10.0.19041.0 EKU spelling."""
from pathlib import Path
import shutil
import subprocess
import unittest


class PublisherEku(unittest.TestCase):
    def test_explicit_code_signing_oid(self):
        source = Path(__file__).with_name("publisher_chain.h").read_text(encoding="utf-8")
        self.assertIn("strcmp(oid, szOID_PKIX_KP_CODE_SIGNING) == 0", source)
        self.assertNotIn("szOID_KP_CODE_SIGNING", source)
        self.assertNotRegex(source, r"(?m)^\s*#\s*define\s+szOID_PKIX_KP_CODE_SIGNING\b")

    @unittest.skipUnless(shutil.which("cl.exe"), "MSVC developer shell required")
    def test_sdk_syntax(self):
        subprocess.run(["cl.exe", "/nologo", "/TC", "/std:c11", "/Zs", "/W4", "publisher.c"],
                       cwd=Path(__file__).resolve().parent, check=True)


if __name__ == "__main__":
    unittest.main()
