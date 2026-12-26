"""Ephemeral synthetic-only update signing and paired build coordination.

No caller-supplied signing key, no serialized private key, no deployment.
Only public keys and signed synthetic envelopes leave this process.
"""
from datetime import datetime, timedelta, timezone
import base64
import hashlib
import json
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from courtmon import signed_updates as signed

SERVER = "https://license.example.invalid"
MANIFEST_URL = "https://updates.example.invalid/latest.json"


def _public(key):
    return key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)


class SyntheticSigningSession:
    """Fresh process-memory signing key; accepts no external key material."""
    __slots__ = ("_update", "license_public", "update_public")

    def __init__(self):
        # The license private key is deliberately not retained.
        self.license_public = _public(Ed25519PrivateKey.generate())
        self._update = Ed25519PrivateKey.generate()
        self.update_public = _public(self._update)
        from courtmon.build_config import DEV_SERVER_PUBLIC_KEY_PEM
        if (self.license_public == self.update_public or self.license_public == DEV_SERVER_PUBLIC_KEY_PEM
                or self.update_public == DEV_SERVER_PUBLIC_KEY_PEM):
            raise ValueError("Synthetic keys must be distinct")

    def sign_manifest(self, package, exe, version, build, output, *, package_only):
        """Sign fixed .invalid origins; never writes/serializes the private key."""
        from tools.packaging.sign_update_manifest import _asset
        from tools.packaging.synthetic_commercial_build import assert_no_reparse
        if type(package_only) is not bool:
            raise ValueError("Invalid synthetic manifest mode")
        package, output = Path(package), Path(output)
        for path in (package, output):
            assert_no_reparse(path)
        assets = {"package": _asset(package, "https://updates.example.invalid/app.zip", b"PK")}
        if not package_only:
            exe = Path(exe)
            assert_no_reparse(exe)
            assets["exe"] = _asset(exe, "https://updates.example.invalid/app.exe", b"MZ")
        now = datetime.now(timezone.utc).replace(microsecond=0)
        payload = {"format": signed.PACKAGE_ONLY_FORMAT if package_only else signed.FORMAT,
                   "channel": signed.CHANNEL, "version": version, "build": build,
                   "issued_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "expires_at": (now + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "notes": "Synthetic offline build; not production", "assets": assets}
        raw = json.dumps({"payload": payload,
                          "signature": base64.b64encode(self._update.sign(signed.canonical(payload))).decode("ascii")},
                         ensure_ascii=False, indent=2).encode("utf-8")
        signed.verify_manifest(raw, self.update_public, MANIFEST_URL, 0, now=now)
        # New build root only: fail if any envelope already exists.
        with output.open("xb") as f:
            f.write(raw)
        return output


def require_pair_numbers(base, successor):
    if (type(base) is not int or type(successor) is not int
            or not 1 <= base < successor <= 65535):
        raise ValueError("Pair needs distinct increasing Windows build numbers")


def compile_pair(root, destination, commit, tree, dependencies, vcvars, iscc,
                 base_number, successor_number, expected_tree):
    """Compile two exact isolated test builds, both signed by one in-memory key.

    Invoke only following the builder's read-only preflight and explicit approval.
    A failure leaves diagnostic outputs but never a successful pair report.
    """
    from tools.packaging import synthetic_commercial_build as builder
    from tools.packaging.synthetic_pair_gate import SyntheticBundle, validate_pair
    require_pair_numbers(base_number, successor_number)
    if not expected_tree or not builder.COMMIT.fullmatch(expected_tree):
        raise ValueError("Pair requires independently verified source tree")
    root, destination = Path(root), Path(destination)
    builder.check_paths(root, destination, vcvars, iscc)
    destination.mkdir()
    session = SyntheticSigningSession()
    bundles, reports = [], []
    for build in (base_number, successor_number):
        out = destination / ("build-" + str(build))
        report = builder.compile_only(root, out, commit, tree, dependencies, vcvars, iscc,
                                      build, expected_tree, package_only=True, signing_session=session)
        if (report.get("source") != commit or report.get("source_tree") != expected_tree
                or type(report.get("build")) is not int or report["build"] != build
                or report.get("synthetic_only") is not True
                or report.get("installed_or_launched") is not False
                or report.get("native_install_acceptance") is not False):
            raise ValueError("Unexpected synthetic build report")
        runtime = out / "runtime"
        package = out / "source" / "dist" / "package" / "CourtMonitor-win64.zip"
        envelope = package.with_name("synthetic-manifest.json")
        public = (runtime / "synthetic-license-public.pem").read_bytes()
        update = (runtime / "synthetic-update-public.pem").read_bytes()
        if public != session.license_public or update != session.update_public:
            raise ValueError("Compiled pair did not retain the shared synthetic identity")
        if (runtime / "synthetic-update-private.tmp").exists():
            raise ValueError("Unexpected serialized key artifact")
        setup = out / "source" / "installer_out" / ("CourtMonitorCommercialSetup-synthetic-" + commit[:8] + ".exe")
        if (builder.sha_file(setup) != report.get("setup_sha256")
                or builder.sha_file(package) != report.get("package_sha256")
                or builder.sha_file(envelope) != report.get("manifest_sha256")
                or report.get("manifest_format") != signed.PACKAGE_ONLY_FORMAT):
            raise ValueError("Synthetic pair build report digest mismatch")
        bundles.append(SyntheticBundle(build, report["version"], public, update,
                                       SERVER, MANIFEST_URL, envelope.read_bytes(), package))
        reports.append({"build": build, "root": out.name,
                        "setup_sha256": report["setup_sha256"],
                        "package_sha256": report["package_sha256"]})
    evidence = validate_pair(*bundles, now=datetime.now(timezone.utc))
    evidence.update({"source": commit, "source_tree": expected_tree, "builds": reports,
                     "private_key_serialized": False, "native_install_acceptance": False})
    with (destination / "pair-report.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(evidence, f, indent=2)
    return evidence
