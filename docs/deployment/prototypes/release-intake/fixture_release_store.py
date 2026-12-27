"""Fixture-only release staging model, never a deployment service.

Owns a TemporaryDirectory, has no external path or network input, and keeps
approvals and receipts only in memory. Uses prototype release_intake to
revalidate exact artifact bytes. No production authorization or durability
claim; tests exercise atomic pointer transitions locally.
"""
from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import tempfile
from threading import RLock

from courtmon.signed_updates import SignedUpdateError
from release_intake import validate_intake

FIXTURE_MAX = 4 * 1024 * 1024


@dataclass(frozen=True)
class Receipt:
    sequence: int
    action: str
    previous_build: int | None
    current_build: int | None
    manifest_sha256: str | None


class FixtureReleaseStore:
    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="release-store-fixture-")
        self.root = Path(self._tmp.name)
        self._lock = RLock()
        self._staged = {}
        self._current = None
        self._receipts = []

    def close(self):
        self._tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @property
    def receipts(self):
        return tuple(self._receipts)

    @property
    def current(self):
        return self._current

    def manifest_bytes(self):
        p = self.root / "current.json"
        return p.read_bytes() if p.exists() else None

    @staticmethod
    def _write(path, data):
        with path.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())

    def stage(self, approval, manifest, public_key, package, now):
        """Approval is external trusted fixture data, not upload metadata."""
        if type(package) is not bytes or len(package) > FIXTURE_MAX:
            raise SignedUpdateError("fixture package exceeds limit")
        result = validate_intake(approval, manifest, public_key,
                                 io.BytesIO(package), now)
        with self._lock:
            target = self.root / f"b{result.build}"
            if result.build in self._staged or target.exists():
                raise SignedUpdateError("immutable release already staged")
            with tempfile.TemporaryDirectory(dir=self.root, prefix="pending-") as work:
                source = Path(work) / "release"
                source.mkdir()
                self._write(source / "manifest.json", manifest)
                self._write(source / "package.zip", package)
                with (source / "package.zip").open("rb") as f:
                    reread = validate_intake(approval, (source / "manifest.json").read_bytes(),
                                             public_key, f, now)
                if reread != result:
                    raise SignedUpdateError("readback differs")
                # Single fixture instance owns the directory and lock.
                source.rename(target)
            self._staged[result.build] = (approval, public_key, result)
            return result

    def _verified(self, build, approval, now):
        expected_approval, key, expected = self._staged[build]
        if approval != expected_approval:
            raise SignedUpdateError("approval differs from staged record")
        d = self.root / f"b{build}"
        raw = (d / "manifest.json").read_bytes()
        with (d / "package.zip").open("rb") as f:
            found = validate_intake(approval, raw, key, f, now)
        if found != expected:
            raise SignedUpdateError("stored release differs")
        return raw, found.manifest_sha256

    def _assert_current(self):
        current = self.manifest_bytes()
        if self._current is None:
            if current is not None:
                raise SignedUpdateError("unexpected current manifest")
        elif current is None or hashlib.sha256(current).hexdigest() != (
                self._staged[self._current][2].manifest_sha256):
            raise SignedUpdateError("current manifest changed")

    def _replace(self, raw):
        target = self.root / "current.json"
        if raw is None:
            target.unlink()
            return
        with tempfile.TemporaryDirectory(dir=self.root, prefix="pointer-") as work:
            pending = Path(work) / "manifest.json"
            self._write(pending, raw)
            os.replace(pending, target)

    def promote(self, approval, now):
        with self._lock:
            self._assert_current()
            build = approval.build
            if build not in self._staged or (
                self._current is not None and
                (build <= self._current or approval.previous_build != self._current)
            ):
                raise SignedUpdateError("not a forward staged release")
            raw, digest = self._verified(build, approval, now)
            previous = self._current
            self._replace(raw)
            self._current = build
            receipt = Receipt(len(self._receipts) + 1, "promote", previous, build, digest)
            self._receipts.append(receipt)
            return receipt

    def rollback(self, receipt, prior_approval, now, *, explicitly_approved=False):
        """Only reverse the latest exact transition, with a separate approval."""
        with self._lock:
            self._assert_current()
            if (explicitly_approved is not True or not self._receipts
                    or self._receipts[-1] != receipt or receipt.action != "promote"
                    or receipt.current_build != self._current):
                raise SignedUpdateError("rollback not approved or stale")
            previous = receipt.previous_build
            if previous is None:
                if prior_approval is not None:
                    raise SignedUpdateError("rollback destination differs")
                raw, digest = None, None
            else:
                if prior_approval is None or prior_approval.build != previous:
                    raise SignedUpdateError("exact prior approval required")
                raw, digest = self._verified(previous, prior_approval, now)
            self._replace(raw)
            self._current = previous
            result = Receipt(len(self._receipts) + 1, "rollback", receipt.current_build, previous, digest)
            self._receipts.append(result)
            return result
