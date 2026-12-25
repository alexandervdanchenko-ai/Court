"""Portable fixture/provenance checks; these do NOT execute Swift."""
import base64
import hashlib
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
RESOURCE = ROOT / "ios/CourtCore/Tests/CourtCoreTests/Fixtures/phone_status_display_fixture.json"
SHARED = ROOT / "tests/fixtures/phone_status_display_fixture.json"
SOURCE = ROOT / "ios/CourtCore/Sources/CourtCore/IndependentPhoneStatusDisplay.swift"
XCTEST = ROOT / "ios/CourtCore/Tests/CourtCoreTests/IndependentPhoneStatusDisplayTests.swift"
PACKAGE = ROOT / "ios/CourtCore/Package.swift"


class StatusFixtureContract(unittest.TestCase):
    def setUp(self):
        self.raw = RESOURCE.read_bytes()
        self.fixture = json.loads(self.raw)
        self.source = SOURCE.read_text(encoding="utf-8")

    def test_exact_common_fixture_bytes(self):
        self.assertEqual(self.raw, SHARED.read_bytes())
        blob = hashlib.sha1(f"blob {len(self.raw)}\0".encode()+self.raw).hexdigest()
        self.assertEqual(blob, "a88ebd3f9dc3a7abb73dc6d6355320425ef488cc")
        self.assertIn("not-a-real-signature-or-token", self.fixture["kind"])
        self.assertNotIn(b"pm2_", self.raw)

    def test_existing_v1_payload_fields_and_canonical_bytes(self):
        envelope = self.fixture["envelope"]
        self.assertEqual(set(envelope), {"payload", "sig"})
        payload = envelope["payload"]
        self.assertEqual(set(payload), {"v", "audience", "key_id", "device_id", "grant_tag", "nonce",
                                       "checked_at", "access_until"})
        self.assertEqual(payload["v"], 1)
        self.assertEqual(payload["audience"], "courtmonitor-commercial-mobile")
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        self.assertEqual(canonical, self.fixture["canonical_payload_utf8"].encode())
        self.assertEqual(json.dumps(envelope, sort_keys=True, separators=(",", ":")),
                         self.fixture["canonical_envelope_utf8"])

    def test_fixture_callback_is_noncryptographic_and_exact(self):
        payload, encoded = self.fixture["envelope"]["payload"], self.fixture["envelope"]["sig"]
        sig = hashlib.sha512(b"synthetic-dummy-signature/" + self.fixture["canonical_payload_utf8"].encode()).digest()
        self.assertEqual(base64.b64decode(encoded, validate=True), sig)
        self.assertEqual(base64.b64encode(sig).decode(), encoded)
        self.assertEqual(len(base64.urlsafe_b64decode(payload["nonce"]+"==")),16)
        self.assertEqual(payload["access_until"]-payload["checked_at"],60)

    def test_bounded_source_parser_and_exact_context_seam(self):
        for needle in ("maxBytes = 4096", "maxTime: Int64 = 4_102_444_800", "ttl: Int64 = 60",
                       "values[key] == nil", "guard p == nil", "guard sig == nil", "pos == bytes.count",
                       "Set(values.keys) == IndependentPhoneStatusDisplay.fields", "$0 != 92",
                       "SharedLinkPageReceiver.Admission", "a.role == 1, a.consent",
                       "current == expected", "a.expires - a.issued", "expected.expectedGrantTag",
                       "expected.keyID", "expected.deviceID", "signature.base64EncodedString() == encoded",
                       "guard try verifier(Data(canonical.utf8), signature)"):
            self.assertIn(needle,self.source)
        # Exclude generic JSON decoders in executable source, not a comment explaining why.
        code = "\n".join(x for x in self.source.splitlines() if not x.lstrip().startswith("//"))
        self.assertNotIn("JSONSerialization",code)
        self.assertNotIn("JSONDecoder",code)
        self.assertNotIn("URLSession",code)
        self.assertNotIn("CryptoKit",code)
        self.assertNotIn("Keychain",code)

    def test_status_only_lifecycle_structure_and_fixture_target(self):
        for needle in ("pending === request", "pending = nil  // spend BEFORE",
                       "epoch === attempt", "nonceFence.claim(nonce)", "NSLock()",
                       "time >= lastTime", "min(signedUntil, expected.admission.expires)",
                       "return View(.unknownOffline)", "func invalidate() { clear() }",
                       "Это срок проверки, а не срок подписки."):
            self.assertIn(needle,self.source)
        self.assertIn('.copy("Fixtures")', PACKAGE.read_text(encoding="utf-8"))
        tests = XCTEST.read_text(encoding="utf-8")
        for needle in ("testExactFixtureAndFormatter", "testMalformedDuplicateAndPrivateFieldsRejectBeforeVerifier",
                       "testOldCallbackAndSharedNonceFenceAcrossRekey", "testReentrantNewRequestCannotBeOverwritten",
                       "testLocalExpiryCapRollbackAndConsent", "testOfflineAndExplicitInvalidationClearStatus"):
            self.assertIn(needle,tests)
        self.assertIn("synthetic-dummy-signature/", tests)
        self.assertNotIn("synthetic-dummy-signature/",self.source)


if __name__ == "__main__":
    unittest.main()
