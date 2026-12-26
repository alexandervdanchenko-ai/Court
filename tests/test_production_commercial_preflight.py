"""Fictional offline release-input validation, not live service acceptance."""
import hashlib
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from courtmon.build_config import DEV_SERVER_PUBLIC_KEY_PEM
from tools.packaging.production_commercial_preflight import validate_production_inputs

# Public test-vector bytes only: no private-key generation, files or network.
def pem(raw_hex):
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(raw_hex)).public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


def pin(value):
    key = serialization.load_pem_public_key(value)
    return hashlib.sha256(key.public_bytes(serialization.Encoding.DER,
                          serialization.PublicFormat.SubjectPublicKeyInfo)).hexdigest()


LICENSE = pem("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
UPDATE = pem("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
LIC = "https://license.fictional-courtmonitor-fixture.com"
UP = "https://updates.fictional-courtmonitor-fixture.com"


class ProductionInputTests(unittest.TestCase):
    def validate(self, **changes):
        args = dict(commercial=True, personal_mobile_experiment=False, build=65212,
                    license_origin=LIC, reviewed_license_origin=LIC,
                    update_manifest_url=UP+"/latest.json",
                    package_url=UP+"/build65212/CourtMonitor-win64.zip",
                    reviewed_update_origin=UP, license_public_pem=LICENSE,
                    update_public_pem=UPDATE,
                    reviewed_license_public_sha256=pin(LICENSE),
                    reviewed_update_public_sha256=pin(UPDATE))
        args.update(changes)
        return validate_production_inputs(**args)

    def test_explicit_canonical_inputs(self):
        validated = self.validate()
        self.assertEqual(validated.license_origin,LIC)
        self.assertEqual(validated.update_manifest_url, UP+"/latest.json")
        self.assertEqual(validated.package_url, UP+"/build65212/CourtMonitor-win64.zip")
        self.assertEqual((validated.license_public_sha256,validated.update_public_sha256),
                         (pin(LICENSE),pin(UPDATE)))
        self.assertEqual(validated.build,65212)

    def test_unreviewed_outer_license_origin(self):
        with self.assertRaises(ValueError):
            self.validate(license_origin=UP)

    def test_unsafe_origins(self):
        for bad in ("http://fictional.com","https://127.0.0.1","https://[::1]",
                    "https://localhost","https://a.test","https://a.invalid",
                    "https://a.example","https://a.example.com","https://a.local",
                    "https://a.internal","https://a.com:443","https://a.com/",
                    "https://a.com?","https://a.com#","https://user@a.com",
                    "https://A.com","https://a.com.", "https://а.com",
                    "https://a..com","https://a.com\\evil","https://a.com\n",
                    "https://-a.com","https://a.123"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.validate(license_origin=bad,reviewed_license_origin=bad)
            with self.subTest(update=bad), self.assertRaises(ValueError):
                self.validate(reviewed_update_origin=bad,
                              update_manifest_url=bad+"/latest.json",
                              package_url=bad+"/release.zip")

    def test_cross_origin_or_port_and_malformed_paths(self):
        for bad in (LIC+"/latest.json",UP+".evil/latest.json",UP+":444/latest.json",
                    UP+"@evil.com/latest.json",UP+"/../latest.json",UP+"/%2e/latest.json",
                    UP+"//latest.json",UP+"/x/./latest.json",UP+"/latest.json?x",
                    UP+"/latest.json#",UP+"/latest.json/",UP+"/latest.json ",
                    UP+"/./latest.json",UP+"/file\\latest.json",UP+"/latest.zip"):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.validate(update_manifest_url=bad)
        for bad in (LIC+"/release.zip",UP+":444/release.zip",UP+"/release.exe",
                    UP+"/a/../../release.zip",UP+"/release.zip?x", UP+"/release.zip#"):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.validate(package_url=bad)

    def test_missing_or_wrong_independent_pins(self):
        for bad in (None,"",pin(UPDATE),pin(LICENSE).upper(), "G"*64):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.validate(reviewed_license_public_sha256=bad)
        with self.assertRaises(ValueError):
            self.validate(reviewed_update_public_sha256=pin(LICENSE))

    def test_both_pems_and_distinct_keys(self):
        for bad in (None,b"",b"not-a-key",LICENSE+UPDATE,LICENSE+b"extra"):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.validate(license_public_pem=bad)
        with self.assertRaises(ValueError):
            self.validate(update_public_pem=LICENSE,reviewed_update_public_sha256=pin(LICENSE))
        with self.assertRaises(ValueError):
            self.validate(update_public_pem=DEV_SERVER_PUBLIC_KEY_PEM,
                          reviewed_update_public_sha256=pin(DEV_SERVER_PUBLIC_KEY_PEM))
        with self.assertRaises(ValueError):
            self.validate(license_public_pem=DEV_SERVER_PUBLIC_KEY_PEM,
                          reviewed_license_public_sha256=pin(DEV_SERVER_PUBLIC_KEY_PEM))

    def test_windows_pem_line_endings_canonicalized(self):
        result=self.validate(license_public_pem=LICENSE.replace(b"\n",b"\r\n"))
        self.assertEqual(result.license_public_pem,LICENSE)

    def test_strict_build_channel_flags(self):
        for value in (0,-1,65536,65212.0,True,None,"65212"):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.validate(build=value)
        for value in (None,False,1,"true"):
            with self.subTest(commercial=value),self.assertRaises(ValueError):
                self.validate(commercial=value)
        for value in (None,True,0,"false"):
            with self.subTest(experiment=value),self.assertRaises(ValueError):
                self.validate(personal_mobile_experiment=value)

if __name__=="__main__":
    unittest.main()
