"""Developer-only synthetic transition. Run with python -B -m tools.packaging.synthetic_transition.

Provide two pristine exports and their inventories separately from this patched
coordinator. Preflight by default. Only --compile creates files. Offline VM
fixtures expire in 24 hours.

Omit --reviewed-candidate to keep the original candidate. For a subsequent
reviewed B-E export, supply both IDs from independently checked Git metadata.
An export alone cannot authenticate the commit-to-tree association. Never
derive the expected IDs from the inventory or the coordinator's own checkout.
Never install, launch, publish or accept key input.
"""
import argparse
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import zipfile

from courtmon import commercial_package as archives, signed_updates as signed
from tools.packaging import synthetic_commercial_build as builder
from tools.packaging.sign_update_manifest import _asset
from tools.packaging.synthetic_pair_build import SyntheticSigningSession

BASE = ("2eb4ef5ad6dcde9f69aa2a5078892fd6275d5a20", "aeedc8207936b54164cf89a74771e853ba0ef291")
CANDIDATE = ("543e09021a86fbe7e7f2f5697dac8679bf9d2b93", "e9c7299c66e8b8d698f17046f3c6278fc3f7b488")
STREAM = ("courtmonitor-commercial", "windows", "x64", "development")
ORIGIN = "https://updates.example.invalid"
LEGACY_MANIFEST_URL = ORIGIN + "/latest.json"
URL = ORIGIN + "/updates/v3/" + "/".join(STREAM) + "/manifest.json"


def plan(first):
    if type(first) is not int or not 1 <= first <= 65531:
        raise ValueError("Five increasing Windows builds required")
    return dict(zip("ABCDE", range(first, first + 5)))


def _verify(role, package, raw, up, build):
    if role in ("A", "B"):
        payload = signed.verify_manifest(raw, up, LEGACY_MANIFEST_URL, 0, expected_stream=None)
        verified = archives._verify_verified_archive(package, payload)
        if payload["format"] != signed.PACKAGE_ONLY_FORMAT:
            raise ValueError("Expected V2 package only")
    elif role in ("C", "D", "E"):
        verified = archives._verify_signing_archive(
            package, raw, public_key=up, manifest_url=URL, expected_stream=STREAM)
    else:
        raise ValueError("Unknown role")
    if verified.build != build:
        raise ValueError("Wrong synthetic build")
    return verified


def _envelope(session, role, package, version, build):
    if type(session) is not SyntheticSigningSession:
        raise ValueError("Only ephemeral synthetic sessions supported")
    builder.assert_no_reparse(package)
    asset = _asset(package, "", b"PK")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    payload = dict(format=signed.PACKAGE_ONLY_FORMAT, channel=signed.CHANNEL,
                   version=version, build=build, assets={"package": asset},
                   issued_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   expires_at=(now + timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   notes="Synthetic VM only")
    if role in ("A", "B"):
        asset["url"] = f"{ORIGIN}/synthetic/{build}/{asset['sha256']}.zip"
    else:
        asset["url"] = signed.stream_package_url(URL, STREAM, build, asset["sha256"])
        payload.update(format=signed.STREAM_FORMAT, product=STREAM[0], platform=STREAM[1],
                       architecture=STREAM[2], channel=STREAM[3],
                       artifact_kind=signed.STREAM_ARTIFACT_KIND)
    signature = session._update.sign(signed.canonical(payload))
    raw = json.dumps(dict(payload=payload, signature=base64.b64encode(signature).decode("ascii"))).encode()
    return raw, _verify(role, package, raw, session.update_public, build)


def _frozen(role, exe, session, build):
    from PyInstaller.archive.readers import CArchiveReader
    code = builder.verify_client_pyz(CArchiveReader(str(exe))).extract("courtmon._build")
    builder.verify_constants(code, session.license_public, session.update_public, build,
                             expected_stream=None if role == "A" else STREAM,
                             manifest_url=LEGACY_MANIFEST_URL if role == "A" else URL)


# Run the incoming verifier from the actual predecessor's generated snapshot.
# D is a separate blank installation. Its seed uses current_build=0.
_ADMIT = """
from pathlib import Path
import sys
from courtmon.commercial_package import verify_archive
pkg, envelope, current, expected = sys.argv[1:]
verified = verify_archive(Path(pkg), Path(envelope).read_bytes(), int(current))
if verified.build != int(expected):
    raise ValueError("Unexpected incoming build")
"""


def _candidate_pin(reviewed):
    if reviewed is None:
        return CANDIDATE
    if len(reviewed) != 1:
        raise ValueError("Supply exactly one reviewed candidate pair")
    commit, tree = reviewed[0]
    if (any(not builder.COMMIT.fullmatch(value) or value == "0" * 40
            for value in (commit, tree)) or commit == tree):
        raise ValueError("Expected distinct exact lowercase Git commit and tree IDs")
    if {commit, tree}.intersection(BASE):
        raise ValueError("The legacy base is reserved for A")
    if (commit, tree) != CANDIDATE and {commit, tree}.intersection(CANDIDATE):
        raise ValueError("Mixed original candidate pins")
    return commit, tree


def _compile(args, numbers, sources, *, candidate_pin=CANDIDATE):
    dest = args.build_root
    dest.mkdir()
    session = SyntheticSigningSession()
    runners, records, digests = {}, {}, {}

    def remember(path):
        builder.assert_no_reparse(path)
        digests[path.relative_to(dest).as_posix()] = builder.sha_file(path)

    for role, build in numbers.items():
        pin = BASE if role == "A" else candidate_pin
        root, tree = sources[pin]
        out = dest / role
        url = LEGACY_MANIFEST_URL if role == "A" else URL
        flags = () if role == "A" else ("--v3-channel", STREAM[3])
        run, version, vid, count, exe, package, envelope = builder._compile_payload(
            root, out, pin[0], tree, args.vcvars64, build, pin[1], session, url, flags)
        runners[role] = run
        for kind, public in (("license", session.license_public), ("update", session.update_public)):
            path = out / "runtime" / f"synthetic-{kind}-public.pem"
            if path.read_bytes() != public:
                raise ValueError("Synthetic identity mismatch")
            remember(path)
        _frozen(role, exe, session, build)
        raw, verified = _envelope(session, role, package, version, build)
        builder.verify_built_exe(exe, verified.manifest)
        with zipfile.ZipFile(package) as archive:
            builder.verify_client_artifact_names(archive.namelist())
        with envelope.open("xb") as file:
            file.write(raw)
        for path in (exe, package, envelope):
            remember(path)
        predecessors = {"A": "A", "B": "A", "C": "B", "D": "D", "E": "BCD"}
        for previous in predecessors[role]:
            current = 0 if previous == role else numbers[previous]
            runners[previous]([sys.executable, "-B", "-c", _ADMIT, str(package),
                               str(envelope), str(current), str(build)])
        setup = role in ("A", "D")
        if setup:
            archives.verify_installed(package.parent / vid, verified)
            installer, signed_pe = builder._compile_setup(
                run, out / "source", args.iscc, version, vid, pin[0])
            if signed_pe:
                raise ValueError("Unexpected Authenticode directory")
            archives.verify_installed(package.parent / vid, verified)
            remember(installer)
        records[role] = dict(commit=pin[0], tree=pin[1], blobs=count, build=build, version=version,
                             setup=setup, client_url=url, envelope=json.loads(raw)["payload"])

    for name, digest in digests.items():
        builder.assert_no_reparse(dest / name)
        if builder.sha_file(dest / name) != digest:
            raise ValueError("Artifact changed during build")
    for role, build in numbers.items():
        folder = dest / role / "source" / "dist" / "package"
        _verify(role, folder / "CourtMonitor-win64.zip", (folder / "synthetic-manifest.json").read_bytes(),
                session.update_public, build)
    with (dest / "transition.json").open("x", encoding="utf-8") as file:
        json.dump(dict(synthetic_only=True, native_install_acceptance=False,
                       installed_or_launched=False, builds=records, sha256=digests), file, indent=2)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    for name in ("base", "base-inventory", "candidate", "candidate-inventory",
                 "build-root", "vcvars64", "iscc"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--first-build", type=int, required=True)
    parser.add_argument("--reviewed-candidate", nargs=2, action="append", metavar=("COMMIT", "TREE"),
                        help="One externally verified commit/tree pair for B through E only")
    parser.add_argument("--compile", action="store_true")
    args = parser.parse_args(argv)
    numbers = plan(args.first_build)
    candidate_pin = _candidate_pin(args.reviewed_candidate)
    sources = {}
    for pin, root, inventory in ((BASE, args.base, args.base_inventory),
                                 (candidate_pin, args.candidate, args.candidate_inventory)):
        tree, _ = builder.preflight(root, args.build_root, pin[0], args.vcvars64,
                                    args.iscc, inventory, pin[1])
        sources[pin] = root, tree
    if args.compile:
        _compile(args, numbers, sources, candidate_pin=candidate_pin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
