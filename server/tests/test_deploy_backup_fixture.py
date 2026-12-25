"""Actual SQLite fixture tests; no production DB or network dependencies."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from admincenter.storage import SCHEMA
from deploy_backup_fixture import (
    SOURCE, SNAPSHOT, RESTORED, BackupFixtureError, Snapshot,
    snapshot_fixture, rehearse_restore,
)


class BackupRehearsalTests(unittest.TestCase):
    def setUp(self):
        mode = patch.dict(os.environ, {"COURTMON_LICENSE_MODE": "development"})
        mode.start()
        self.addCleanup(mode.stop)
        self.tmp = tempfile.TemporaryDirectory(prefix="synthetic-vps-backup-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.src = self.root / SOURCE
        self.backup = self.root / SNAPSHOT
        self.restored = self.root / RESTORED
        # Reserve a private fixture file before sqlite initializes it.
        fd = os.open(self.src, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.src)) as conn, conn:
            conn.executescript(SCHEMA)
            conn.execute("CREATE TABLE _courtmon_synthetic_backup_marker(kind TEXT NOT NULL)")
            conn.execute("INSERT INTO _courtmon_synthetic_backup_marker VALUES (?)",
                         ("courtmonitor-synthetic-licensing-v1",))
            conn.execute("INSERT INTO firms(name, tariff, created_at) VALUES (?,?,?)",
                         ("synthetic-account-no-real-data", '{"price":"2000.00"}', "2026-12-23T00:00:00Z"))

    def rows(self, p):
        with closing(sqlite3.connect(p.as_uri() + "?mode=ro", uri=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            return conn.execute("SELECT id,name,tariff FROM firms ORDER BY id").fetchall()

    def hash(self, path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def scratch_files(self):
        return list(self.root.glob(".synthetic-vps-*"))

    def test_actual_schema_and_restore_never_overwrites_source(self):
        original = self.hash(self.src)
        info = snapshot_fixture(self.root)
        self.assertEqual(info.sha256, self.hash(self.backup))
        self.assertEqual(info.size, self.backup.stat().st_size)
        self.assertNotIn("synthetic-account-no-real-data", repr(info))
        copied = rehearse_restore(self.root, info)
        self.assertEqual(copied.sha256, self.hash(self.restored))
        self.assertEqual(self.rows(self.src), self.rows(self.restored))
        self.assertEqual(self.hash(self.src), original)
        self.assertFalse(self.scratch_files())
        self.assertEqual(self.backup.stat().st_nlink, 1)
        self.assertEqual(self.restored.stat().st_nlink, 1)

    def test_snapshot_includes_committed_uncheckpointed_wal(self):
        with closing(sqlite3.connect(self.src)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            writer.execute("PRAGMA wal_autocheckpoint=0")
            writer.execute("INSERT INTO firms(name,created_at) VALUES (?,?)",
                           ("synthetic-recent-wal", "2026-12-23T01:00:00Z"))
            writer.commit()
            self.assertTrue(Path(str(self.src) + "-wal").stat().st_size > 0)
            primary = self.hash(self.src)
            info = snapshot_fixture(self.root)
            self.assertEqual(self.hash(self.src), primary)
            self.assertEqual(self.rows(self.backup), self.rows(self.src))
            self.assertEqual(len(self.rows(self.backup)), 2)
            self.assertFalse(Path(str(self.backup) + "-wal").exists())
            rehearse_restore(self.root, info)
            self.assertEqual(self.rows(self.backup), self.rows(self.restored))
            self.assertFalse(Path(str(self.restored) + "-wal").exists())

    def test_fixed_source_and_target_never_overwrite_existing(self):
        sentinel = b"synthetic existing target"
        self.backup.write_bytes(sentinel)
        with self.assertRaises(BackupFixtureError):
            snapshot_fixture(self.root)
        self.assertEqual(self.backup.read_bytes(), sentinel)
        self.backup.unlink()  # only this explicitly created fixture sentinel
        info = snapshot_fixture(self.root)
        self.restored.write_bytes(sentinel)
        with self.assertRaises(BackupFixtureError):
            rehearse_restore(self.root, info)
        self.assertEqual(self.restored.read_bytes(), sentinel)
        self.assertFalse(self.scratch_files())

    def test_destination_created_after_initial_check_is_never_overwritten(self):
        real_link = os.link

        def concurrent_publication(src, target):
            Path(target).write_bytes(b"synthetic competing publication")
            return real_link(src, target)

        with patch("deploy_backup_fixture.os.link", side_effect=concurrent_publication):
            with self.assertRaises(BackupFixtureError):
                snapshot_fixture(self.root)
        self.assertEqual(self.backup.read_bytes(), b"synthetic competing publication")
        self.assertFalse(self.scratch_files())

    def test_standalone_destinations_reject_all_orphan_sidecars(self):
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix, operation="backup"):
                sidecar = Path(str(self.backup) + suffix)
                sidecar.write_bytes(b"foreign fixture sidecar")
                with self.assertRaisesRegex(BackupFixtureError, "^Standalone fixture sidecar present$"):
                    snapshot_fixture(self.root)
                self.assertFalse(self.backup.exists())
                self.assertEqual(sidecar.read_bytes(), b"foreign fixture sidecar")
                sidecar.unlink()
        info = snapshot_fixture(self.root)
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix, operation="restore"):
                sidecar = Path(str(self.restored) + suffix)
                sidecar.write_bytes(b"foreign fixture sidecar")
                with self.assertRaisesRegex(BackupFixtureError, "^Standalone fixture sidecar present$"):
                    rehearse_restore(self.root, info)
                self.assertFalse(self.restored.exists())
                self.assertEqual(sidecar.read_bytes(), b"foreign fixture sidecar")
                sidecar.unlink()
        self.assertFalse(self.scratch_files())

    def test_restore_refuses_unverified_source_sidecars_even_with_matching_main(self):
        info = snapshot_fixture(self.root)
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                sidecar = Path(str(self.backup) + suffix)
                sidecar.write_bytes(b"foreign fixture sidecar")
                self.assertEqual(self.hash(self.backup), info.sha256)
                with self.assertRaisesRegex(BackupFixtureError, "^Standalone fixture sidecar present$"):
                    rehearse_restore(self.root, info)
                self.assertEqual(sidecar.read_bytes(), b"foreign fixture sidecar")
                self.assertFalse(self.restored.exists())
                sidecar.unlink()
        self.assertFalse(self.scratch_files())

    @unittest.skipUnless(os.name == "posix", "POSIX dangling link fixture")
    def test_dangling_sidecar_links_fail_without_removing_link(self):
        info = snapshot_fixture(self.root)
        for path in (self.backup, self.restored):
            sidecar = Path(str(path) + "-wal")
            sidecar.symlink_to(self.root / "not-present.sqlite")
            with self.assertRaisesRegex(BackupFixtureError, "^Standalone fixture sidecar present$"):
                rehearse_restore(self.root, info)
            self.assertTrue(sidecar.is_symlink())
            self.assertFalse(sidecar.exists())
            self.assertFalse(self.restored.exists())
            sidecar.unlink()
        self.assertFalse(self.scratch_files())

    def test_sidecar_racing_exclusive_publication_rolls_back_own_target(self):
        real_link = os.link
        sidecar = Path(str(self.backup) + "-journal")
        def race(src, target):
            sidecar.write_bytes(b"foreign race")
            return real_link(src, target)
        with patch("deploy_backup_fixture.os.link", side_effect=race):
            with self.assertRaisesRegex(BackupFixtureError, "^Standalone fixture sidecar present$"):
                snapshot_fixture(self.root)
        self.assertFalse(self.backup.exists())
        self.assertEqual(sidecar.read_bytes(), b"foreign race")
        self.assertFalse(self.scratch_files())

    def test_competing_target_replacement_is_never_deleted(self):
        real_link = os.link
        def race(src, target):
            real_link(src, target)
            target = Path(target)
            target.unlink()
            target.write_bytes(b"foreign replacement")
        with patch("deploy_backup_fixture.os.link", side_effect=race):
            with self.assertRaises(BackupFixtureError):
                snapshot_fixture(self.root)
        self.assertEqual(self.backup.read_bytes(), b"foreign replacement")
        self.assertFalse(self.scratch_files())

    def test_target_replaced_during_final_input_check_is_not_accepted(self):
        from deploy_backup_fixture import _assert_same
        replaced = []
        def race(path, meta):
            _assert_same(path, meta)
            if (path == self.src and self.backup.exists()
                    and self.backup.stat().st_nlink == 1 and not replaced):
                self.backup.unlink()
                self.backup.write_bytes(b"foreign late replacement")
                replaced.append(True)
        with patch("deploy_backup_fixture._assert_same", side_effect=race):
            with self.assertRaises(BackupFixtureError):
                snapshot_fixture(self.root)
        self.assertEqual(replaced, [True])
        self.assertEqual(self.backup.read_bytes(), b"foreign late replacement")
        self.assertFalse(self.scratch_files())

    def test_restore_uses_verified_staged_copy_and_refuses_raced_sidecar(self):
        info = snapshot_fixture(self.root)
        real_connect = sqlite3.connect
        sidecar = Path(str(self.backup) + "-wal")
        seen = []
        def race(database, *args, **kwargs):
            if isinstance(database, str) and "immutable=1" in database:
                self.assertNotEqual(database.split("?")[0], self.backup.as_uri())
                self.assertIn(".synthetic-vps-input-", database)
                seen.append(True)
                sidecar.write_bytes(b"foreign late sidecar")
            return real_connect(database, *args, **kwargs)
        with patch("deploy_backup_fixture.sqlite3.connect", side_effect=race):
            with self.assertRaisesRegex(BackupFixtureError, "^Standalone fixture sidecar present$"):
                rehearse_restore(self.root, info)
        self.assertEqual(seen, [True])
        self.assertEqual(sidecar.read_bytes(), b"foreign late sidecar")
        self.assertEqual(self.hash(self.backup), info.sha256)
        self.assertFalse(self.restored.exists())
        self.assertFalse(self.scratch_files())

    def test_restore_sidecar_racing_final_link_rolls_back_own_target(self):
        info = snapshot_fixture(self.root)
        real_link = os.link
        sidecar = Path(str(self.backup) + "-shm")
        def race(src, target):
            sidecar.write_bytes(b"foreign late sidecar")
            return real_link(src, target)
        with patch("deploy_backup_fixture.os.link", side_effect=race):
            with self.assertRaisesRegex(BackupFixtureError, "^Standalone fixture sidecar present$"):
                rehearse_restore(self.root, info)
        self.assertFalse(self.restored.exists())
        self.assertEqual(sidecar.read_bytes(), b"foreign late sidecar")
        self.assertEqual(self.hash(self.backup), info.sha256)
        self.assertFalse(self.scratch_files())

    def test_restore_rejects_main_change_after_staging(self):
        info = snapshot_fixture(self.root)
        real_connect = sqlite3.connect
        def race(database, *args, **kwargs):
            if isinstance(database, str) and "immutable=1" in database:
                with self.backup.open("rb+") as f:
                    f.seek(-1, os.SEEK_END)
                    last = f.read(1)
                    f.seek(-1, os.SEEK_END)
                    f.write(bytes([last[0] ^ 1]))
            return real_connect(database, *args, **kwargs)
        with patch("deploy_backup_fixture.sqlite3.connect", side_effect=race):
            with self.assertRaisesRegex(BackupFixtureError, "^Fixture backup digest mismatch$"):
                rehearse_restore(self.root, info)
        self.assertNotEqual(self.hash(self.backup), info.sha256)
        self.assertFalse(self.restored.exists())
        self.assertFalse(self.scratch_files())

    @unittest.skipUnless(os.name == "posix", "POSIX directory fsync")
    def test_publication_sync_failure_removes_only_own_target(self):
        with patch("deploy_backup_fixture._sync_directory", side_effect=OSError("synthetic fsync failure")):
            with self.assertRaises(BackupFixtureError):
                snapshot_fixture(self.root)
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.scratch_files())

    def test_mutated_backup_refuses_restore(self):
        info = snapshot_fixture(self.root)
        with closing(sqlite3.connect(self.backup)) as conn, conn:
            conn.execute("UPDATE firms SET name=?", ("synthetic-tampered",))
        with self.assertRaisesRegex(BackupFixtureError, "^Fixture backup digest mismatch$"):
            rehearse_restore(self.root, info)
        self.assertFalse(self.restored.exists())

    def test_invalid_fiscal_schema_and_marker_deny_copy(self):
        with closing(sqlite3.connect(self.src)) as conn, conn:
            conn.execute("DELETE FROM _courtmon_synthetic_backup_marker")
            conn.execute("INSERT INTO _courtmon_synthetic_backup_marker VALUES ('not-the-fixture')")
        before = self.hash(self.src)
        with self.assertRaisesRegex(BackupFixtureError, "^Unrecognized synthetic fixture marker$"):
            snapshot_fixture(self.root)
        self.assertEqual(self.hash(self.src), before)
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.scratch_files())

    def test_invalid_foreign_keys_deny_standalone_publication(self):
        with closing(sqlite3.connect(self.src)) as conn, conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.execute("INSERT INTO payments(firm_id,provider,ext_id) VALUES (99999,'synthetic','test')")
        before = self.hash(self.src)
        with self.assertRaisesRegex(BackupFixtureError, "^Fixture referential integrity check failed$"):
            snapshot_fixture(self.root)
        self.assertEqual(self.hash(self.src), before)
        self.assertFalse(self.backup.exists())
        self.assertFalse(self.scratch_files())

    def test_hardlinked_source_denied(self):
        alias = self.root / "synthetic-alias.sqlite"
        os.link(self.src, alias)
        with self.assertRaises(BackupFixtureError):
            snapshot_fixture(self.root)
        self.assertEqual(self.hash(alias), self.hash(self.src))
        self.assertFalse(self.backup.exists())

    def test_explicit_mode_and_dedicated_root_required(self):
        for mode in ("production", "", "unexpected"):
            with patch.dict(os.environ, {"COURTMON_LICENSE_MODE": mode}):
                with self.assertRaises(BackupFixtureError):
                    snapshot_fixture(self.root)
        with self.assertRaises(BackupFixtureError):
            snapshot_fixture(self.root.parent)
        with self.assertRaises(BackupFixtureError):
            snapshot_fixture(Path("."))
        with self.assertRaises(BackupFixtureError):
            rehearse_restore(self.root, "not-a-Snapshot")
        with self.assertRaises(BackupFixtureError):
            Snapshot("not-a-hash", 100)
        self.assertFalse(self.backup.exists())

    def test_sqlite_errors_are_sanitized_no_path_or_records(self):
        self.src.write_bytes(b"not sqlite database" * 100)
        with self.assertRaises(BackupFixtureError) as err:
            snapshot_fixture(self.root)
        self.assertEqual(str(err.exception), "Fixture snapshot or restore failed")
        self.assertNotIn(str(self.root), str(err.exception))
        self.assertFalse(self.scratch_files())
        self.assertFalse(self.backup.exists())


if __name__ == "__main__":
    unittest.main()
