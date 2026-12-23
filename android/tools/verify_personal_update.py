#!/usr/bin/env python3
"""Read-only personal Android update admission gate. No signing or installation.

Use the previously delivered APK and the candidate APK. The configured Android
SDK tools inspect their public manifest and verified signing certificates only.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import sys


MAX_APK_BYTES = 256 * 1024 * 1024
MAX_VERSION_CODE = 2_100_000_000
PACKAGE = "ru.danchenko.courtmonitor.personal"
DEFAULT_CONTRACT = Path(__file__).resolve().parents[1] / "personal/update-contract.properties"
DIGEST = re.compile(r"[0-9a-f]{64}")
NAME = re.compile(r"[0-9]+[.][0-9]+[.][0-9]+-personal")
FIELDS = {
    "applicationId", "lastDelivered.versionCode", "lastDelivered.versionName",
    "lastDelivered.sha256", "lastDelivered.signerSha256", "candidate.versionCode",
    "candidate.versionName",
}


class VerificationError(ValueError):
    pass


@dataclass(frozen=True)
class Contract:
    package: str
    last_code: int
    last_name: str
    last_sha256: str
    signer_sha256: str
    candidate_code: int
    candidate_name: str


@dataclass(frozen=True)
class Identity:
    package: str
    code: int
    name: str
    sha256: str
    signer_sha256s: tuple[str, ...]


def version_code(text: str) -> int:
    if not re.fullmatch(r"[1-9][0-9]{0,9}", text):
        raise VerificationError("Invalid Android versionCode")
    code = int(text)
    if code > MAX_VERSION_CODE:
        raise VerificationError("Android versionCode exceeds limit")
    return code


def parse_contract(text: str) -> Contract:
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        if not sep or not value or key in values:
            raise VerificationError("Invalid or duplicate update metadata")
        values[key] = value
    if set(values) != FIELDS or values["applicationId"] != PACKAGE:
        raise VerificationError("Unexpected personal update metadata or package")
    last = version_code(values["lastDelivered.versionCode"])
    candidate = version_code(values["candidate.versionCode"])
    last_name = values["lastDelivered.versionName"]
    name = values["candidate.versionName"]
    hashes = (values["lastDelivered.sha256"], values["lastDelivered.signerSha256"])
    if candidate <= last or name == last_name or not NAME.fullmatch(name) or not NAME.fullmatch(last_name):
        raise VerificationError("Candidate version must advance the delivered baseline")
    if not all(DIGEST.fullmatch(h) for h in hashes):
        raise VerificationError("Invalid update digest metadata")
    return Contract(PACKAGE, last, last_name, hashes[0], hashes[1], candidate, name)


def parse_badging(text: str) -> tuple[str, int, str]:
    lines = [line for line in text.splitlines() if line.startswith("package:")]
    if len(lines) != 1:
        raise VerificationError("Missing or ambiguous APK package metadata")
    match = re.match(r"^package: name='([A-Za-z0-9_.]+)' versionCode='([0-9]+)' versionName='([^']+)'(?: |$)", lines[0])
    if not match:
        raise VerificationError("Unrecognized APK package metadata")
    package, code, name = match.groups()
    return package, version_code(code), name


def parse_signers(text: str) -> tuple[str, ...]:
    rows: dict[int, str] = {}
    for line in text.splitlines():
        match = re.fullmatch(r"Signer #([1-9][0-9]*) certificate SHA-256 digest: ([0-9A-Fa-f]{64})", line.strip())
        if match:
            index, digest = int(match.group(1)), match.group(2).lower()
            if index in rows or digest in rows.values():
                raise VerificationError("Duplicate APK signer metadata")
            rows[index] = digest
    if not rows or sorted(rows) != list(range(1, len(rows) + 1)):
        raise VerificationError("Missing or ambiguous verified APK signer")
    return tuple(rows[i] for i in sorted(rows))


def file_stamp(path: Path) -> tuple[int, int, int, int]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or not (1 <= info.st_size <= MAX_APK_BYTES):
        raise VerificationError("APK must be a bounded regular file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def hash_apk(path: Path) -> str:
    original = file_stamp(path)
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    if file_stamp(path) != original:
        raise VerificationError("APK changed while being checked")
    return digest.hexdigest()


def run_tool(command: list[str], label: str) -> str:
    try:
        result = subprocess.run(command, shell=False, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise VerificationError(f"{label} unavailable") from exc
    if result.returncode != 0:
        raise VerificationError(f"{label} failed; candidate not admitted")
    if len(result.stdout) > 1024 * 1024:
        raise VerificationError(f"{label} output exceeds limit")
    return result.stdout


def inspect_apk(path: Path, java: Path, build_tools: Path) -> Identity:
    target = path.resolve(strict=True)
    aapt = build_tools / ("aapt2.exe" if os.name == "nt" else "aapt2")
    signer = build_tools / "lib/apksigner.jar"
    if not all(p.is_file() for p in (java, aapt, signer)):
        raise VerificationError("The selected Android SDK inspection tools are incomplete")
    stamp = file_stamp(target)
    initial = hash_apk(target)
    certificates = parse_signers(run_tool([str(java), "-jar", str(signer), "verify", "--print-certs", str(target)], "APK signature verification"))
    package, code, name = parse_badging(run_tool([str(aapt), "dump", "badging", str(target)], "APK manifest inspection"))
    if file_stamp(target) != stamp or hash_apk(target) != initial:
        raise VerificationError("APK changed during signature or metadata check")
    return Identity(package, code, name, initial, certificates)


def update_errors(contract: Contract, prior: Identity, candidate: Identity) -> list[str]:
    errors = []
    expected_signer = (contract.signer_sha256,)
    if (prior.package, prior.code, prior.name, prior.sha256, prior.signer_sha256s) != (
        contract.package, contract.last_code, contract.last_name, contract.last_sha256, expected_signer
    ):
        errors.append("Previously delivered APK differs from the pinned baseline")
    if candidate.package != contract.package:
        errors.append("Candidate package id differs")
    if candidate.code <= prior.code or candidate.code != contract.candidate_code:
        errors.append("Candidate versionCode must advance and match the release contract")
    if candidate.name != contract.candidate_name:
        errors.append("Candidate versionName differs from release contract")
    if candidate.signer_sha256s != expected_signer or candidate.signer_sha256s != prior.signer_sha256s:
        errors.append("Candidate signing certificate differs from the delivered APK")
    if candidate.sha256 == prior.sha256:
        errors.append("Candidate is identical to the already delivered APK")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prior", required=True, type=Path)
    parser.add_argument("--candidate", required=True, type=Path)
    parser.add_argument("--java", required=True, type=Path)
    parser.add_argument("--build-tools", required=True, type=Path)
    parser.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    args = parser.parse_args(argv)
    try:
        contract = parse_contract(args.contract.read_text(encoding="ascii"))
        prior = inspect_apk(args.prior, args.java.resolve(strict=True), args.build_tools.resolve(strict=True))
        candidate = inspect_apk(args.candidate, args.java.resolve(strict=True), args.build_tools.resolve(strict=True))
        errors = update_errors(contract, prior, candidate)
        if errors:
            raise VerificationError("; ".join(errors))
        print(f"COMPATIBLE: {candidate.package} {candidate.name} ({candidate.code}) SHA256={candidate.sha256}")
        print("Signature and metadata only; no installation or delivery performed.")
        return 0
    except (VerificationError, OSError, UnicodeError) as exc:
        print(f"REJECTED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
