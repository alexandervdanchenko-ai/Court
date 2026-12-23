"""Synthetic vendor DLL regression. Never read or print matched credential bytes."""
import hashlib
import importlib.util
import io
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location("check_secrets",ROOT/"tools/packaging/check_secrets.py")
scan=importlib.util.module_from_spec(spec);spec.loader.exec_module(scan)

VENDOR="_internal/PySide6/Qt6Network.dll"


class VendorSecretPolicyTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.path=self.root/VENDOR
        self.path.parent.mkdir(parents=True)
        # Synthetic pattern shape only; split the source literals so the
        # source scanner is not presented with an actual credential marker.
        self.marker=b"-----BEGIN "+b"PRIVATE KEY-----"
        self.original=b"MZ synthetic binary\x00"+self.marker+b"\x00"
        self.path.write_bytes(self.original)

    def policy(self, raw=None, rule="private PEM"):
        if raw is None:raw=self.original
        return patch.object(scan,"ARTIFACT_VENDOR_RULES",
                            {VENDOR:(rule,hashlib.sha256(raw).hexdigest())})

    def test_exact_artifact_path_type_hash_only(self):
        with self.policy():
            self.assertEqual(scan.inspect(self.path,VENDOR,source=False),set())
            # Same bytes at same path in a tracked source are not excepted.
            self.assertIn("private PEM",scan.inspect(self.path,VENDOR,source=True))
            for relative in ("Qt6Network.dll","other/"+VENDOR,
                             VENDOR.replace("PySide6","pyside6"),VENDOR+".bak"):
                with self.subTest(relative=relative):
                    self.assertIn("private PEM",scan.inspect(self.path,relative,source=False))

    def test_mutation_blocks_even_without_pattern(self):
        with self.policy():
            self.path.write_bytes(self.original+b"changed")
            self.assertEqual(scan.inspect(self.path,VENDOR,source=False),
                             {"private PEM","vendor binary hash mismatch"})
            self.path.write_bytes(b"MZ replacement without known pattern")
            self.assertEqual(scan.inspect(self.path,VENDOR,source=False),
                             {"vendor binary hash mismatch"})

    def test_other_rule_remains_blocked_even_for_exact_digest(self):
        token=b"ghp_"+b"A"*36
        raw=self.original+b"\x00"+token
        self.path.write_bytes(raw)
        with self.policy(raw):
            self.assertEqual(scan.inspect(self.path,VENDOR,source=False),{"GitHub token"})
            out=io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(scan.check(self.root,[self.path],False),1)
            self.assertNotIn(token.decode(),out.getvalue())
            self.assertIn("GitHub token",out.getvalue())
        # Changed rule name cannot suppress the actual marker.
        with self.policy(raw,"Telegram token"):
            self.assertEqual(scan.inspect(self.path,VENDOR,source=False),{"private PEM","GitHub token"})

    def test_streamed_hash_not_overlap_hash_and_boundary_match(self):
        raw=b"MZ"+b"x"*58+self.marker+b"\x00"
        self.path.write_bytes(raw)
        with patch.object(scan,"BLOCK",64), self.policy(raw):
            self.assertEqual(scan.inspect(self.path,VENDOR,source=False),set())
            self.assertIn("private PEM",scan.inspect(self.path,VENDOR,source=True))
            self.path.write_bytes(raw+b"changed")
            self.assertIn("vendor binary hash mismatch",scan.inspect(self.path,VENDOR,source=False))

    def test_unrelated_malicious_dll_not_allowlisted(self):
        path=self.root/"unrelated.dll"
        path.write_bytes(b"MZ"+self.marker)
        with self.policy():
            self.assertIn("private PEM",scan.inspect(path,path.name,source=False))

    def test_real_policy_exactly_four_vendor_paths(self):
        self.assertEqual(set(scan.ARTIFACT_VENDOR_RULES),{
            VENDOR,"_internal/PySide6/Qt6Widgets.dll",
            "_internal/PySide6/plugins/tls/qopensslbackend.dll",
            "_internal/PySide6/plugins/tls/qschannelbackend.dll"})
        for rule,digest in scan.ARTIFACT_VENDOR_RULES.values():
            self.assertIn(rule,scan.RULES)
            self.assertRegex(digest,r"^[0-9a-f]{64}$")


if __name__=="__main__":
    unittest.main()
