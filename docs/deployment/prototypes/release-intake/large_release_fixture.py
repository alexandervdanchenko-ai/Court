"""Synthetic bounded large-file variant of DurableFixtureStore.

No production paths. One private temporary root, immutable file blobs and
SQLite metadata. Does not publish an executable or provide deployment access.
Directory-entry durability / actual power loss and platform-specific file ACLs
are intentionally not claimed. A real release actor still requires review.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from courtmon.signed_updates import SignedUpdateError
from release_intake import validate_intake
from durable_release_fixture import FixtureRoot, DurableFixtureStore

FIXTURE_LIMIT = 128 * 1024 * 1024
CHUNK = 256 * 1024
NAME = re.compile(r"b([1-9][0-9]{0,9})\.zip")


class LargeFixtureRoot:
    def __init__(self):
        self._fixture = FixtureRoot()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._fixture.__exit__(*_)

    def open(self, baseline, *, recover_uncommitted=False):
        return LargeFixtureStore(self._fixture, baseline, recover_uncommitted)


class LargeFixtureStore(DurableFixtureStore):
    def __init__(self, root, baseline, recover=False):
        if type(root) is not FixtureRoot:
            raise SignedUpdateError("explicit temporary fixture required")
        self._blobs = root._db.parent / "blobs"
        self._quarantine = root._db.parent / "quarantine"
        self._blobs.mkdir(exist_ok=True)
        self._quarantine.mkdir(exist_ok=True)
        self._recover = recover is True
        super().__init__(root, baseline)
        self._recover = False

    @staticmethod
    def _regular(path):
        info = path.lstat()
        if path.is_symlink() or not stat.S_ISREG(info.st_mode):
            raise SignedUpdateError("unexpected fixture blob")
        return info

    @staticmethod
    def _digest_file(path):
        LargeFixtureStore._regular(path)
        digest = hashlib.sha256()
        size = 0
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                size += len(chunk)
                if size > FIXTURE_LIMIT:
                    raise SignedUpdateError("fixture blob exceeds limit")
                digest.update(chunk)
        return size, digest.hexdigest()

    def _path(self, build):
        if type(build) is not int or not 1 <= build <= 2**31 - 1:
            raise SignedUpdateError("invalid version identity")
        return self._blobs / f"b{build}.zip"

    def _assert_consistent(self):
        super()._assert_consistent()
        self._db.execute("""CREATE TABLE IF NOT EXISTS blob_recovery(
            name TEXT PRIMARY KEY, size INTEGER NOT NULL, sha TEXT NOT NULL)""")
        expected = {self._path(b).name for b, in self._db.execute("SELECT build FROM artifacts")}
        present = set()
        for p in self._blobs.iterdir():
            if not NAME.fullmatch(p.name):
                raise SignedUpdateError("unexpected file in fixture blob directory")
            self._regular(p)
            present.add(p.name)
        if expected - present:
            raise SignedUpdateError("metadata references missing immutable blob")
        extras = present - expected
        if extras and not self._recover:
            raise SignedUpdateError("uncommitted blob; explicit recovery required")
        # Never adopt an uncommitted blob. Quarantine it with its digest, and
        # reconcile a quarantine move that preceded an interrupted metadata commit.
        for name in sorted(extras):
            path = self._blobs / name
            size, digest = self._digest_file(path)
            dest = self._quarantine / f"{name}-{digest}"
            if dest.exists() or dest.is_symlink():
                raise SignedUpdateError("quarantine collision")
            os.replace(path, dest)
        recorded = dict((name, (size, sha)) for name, size, sha in
                        self._db.execute("SELECT name,size,sha FROM blob_recovery"))
        actual = {}
        for path in self._quarantine.iterdir():
            m = re.fullmatch(r"(b[1-9][0-9]{0,9}\.zip)-([0-9a-f]{64})", path.name)
            if not m:
                raise SignedUpdateError("unexpected quarantine entry")
            size, digest = self._digest_file(path)
            if digest != m.group(2):
                raise SignedUpdateError("quarantine bytes differ")
            actual[path.name] = (size, digest)
            if path.name not in recorded:
                if not self._recover:
                    raise SignedUpdateError("unrecorded quarantine; explicit recovery required")
                self._db.execute("INSERT INTO blob_recovery VALUES(?,?,?)",
                                 (path.name, size, digest))
            elif recorded[path.name] != actual[path.name]:
                raise SignedUpdateError("quarantine history differs")
        if recorded.keys() - actual.keys():
            raise SignedUpdateError("quarantine entry missing")

    def recovery_history(self):
        return tuple(self._db.execute("SELECT name,size,sha FROM blob_recovery ORDER BY name"))

    def _verify(self, build, ref, now):
        approval, key = self._approved(build, ref)
        row = self._db.execute("SELECT manifest,package FROM artifacts WHERE build=?", (build,)).fetchone()
        if row is None:
            raise SignedUpdateError("missing staged artifact")
        descriptor = json.loads(row[1])
        path = self._path(build)
        info = self._regular(path)
        if (set(descriptor) != {"size", "sha256"} or
                type(descriptor["size"]) is not int or
                not 0 < descriptor["size"] <= FIXTURE_LIMIT or info.st_size != descriptor["size"]):
            raise SignedUpdateError("invalid file descriptor")
        with path.open("rb") as f:
            result = validate_intake(approval, row[0], key, f, now)
        if descriptor != {"size": result.package_size, "sha256": result.package_sha256}:
            raise SignedUpdateError("stored descriptor differs")
        return approval, row[0], result

    def stage_stream(self, build, ref, manifest, stream, now):
        """Bounded local stream only; no URL fetch, executable or arbitrary path."""
        if type(manifest) is not bytes or len(manifest) > 64 * 1024:
            raise SignedUpdateError("invalid fixture manifest")
        target = self._path(build)
        created = None
        try:
            with self._tx():
                self._assert_consistent()
                approval, key = self._approved(build, ref)
                if self._db.execute("SELECT 1 FROM artifacts WHERE build=?", (build,)).fetchone():
                    raise SignedUpdateError("immutable artifact exists")
                if target.exists() or target.is_symlink():
                    raise SignedUpdateError("immutable blob exists")
                # Temporary directory outside the canonical blob namespace.
                with tempfile.TemporaryDirectory(dir=self._blobs.parent, prefix="spool-") as work:
                    candidate = Path(work) / "candidate.zip"
                    count = 0
                    with candidate.open("xb") as f:
                        while True:
                            chunk = stream.read(CHUNK)
                            if type(chunk) is not bytes or len(chunk) > CHUNK:
                                raise SignedUpdateError("invalid fixture stream")
                            if not chunk:
                                break
                            count += len(chunk)
                            if count > FIXTURE_LIMIT:
                                raise SignedUpdateError("fixture stream exceeds size limit")
                            f.write(chunk)
                        f.flush()
                        os.fsync(f.fileno())
                    with candidate.open("rb") as f:
                        result = validate_intake(approval, manifest, key, f, now)
                    # No replacing any path, even if an equal blob already exists.
                    os.link(candidate, target)
                    info = self._regular(target)
                    created = (info.st_dev, info.st_ino)
                    descriptor = json.dumps({"size": result.package_size,
                                             "sha256": result.package_sha256}, sort_keys=True).encode()
                    self._db.execute("INSERT INTO artifacts VALUES(?,?,?)", (build, manifest, descriptor))
                    _, _, reread = self._verify(build, ref, now)
                    if reread != result:
                        raise SignedUpdateError("blob readback differs")
                    self._append("stage", build, None, ref)
                return result
        except BaseException:
            # Clean up only a file created by this invocation and only when DB
            # rollback is known. A lost process leaves a quarantinable orphan.
            if self._db.in_transaction:
                self._db.rollback()
            if created is not None and not self._db.execute(
                    "SELECT 1 FROM artifacts WHERE build=?", (build,)).fetchone():
                info = self._regular(target)
                if (info.st_dev, info.st_ino) == created:
                    target.unlink()
            raise

    def stage(self, *_):
        raise SignedUpdateError("stream-only large fixture")
