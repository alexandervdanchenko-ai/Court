# Offline SQLite backup/restore rehearsal

The licensing-only VPS preflight checks configuration/path metadata. This
separate test demonstrates a consistent SQLite snapshot and restoration to
a third new database, including committed pages in WAL. It deliberately
cannot access a real seller/user database. No backup is sent off-host.

The fixture-only API requires explicit COURTMON_LICENSE_MODE=development,
a canonical absolute synthetic-vps-backup-* directory, fixed source/
backup/restored names, a unique regular file (no symlinks/hardlinks), and
the explicit synthetic marker plus licensing schema. It does not import
the running application or open a network endpoint. Unix fixture directory
and files require private mode bits; Windows tests use only synthetic data
and do not certify actual Windows ACLs.

SQLite's backup API reads a mode=ro connection without immutable=1 (so
committed WAL remains visible). The destination is exclusively created,
converted to standalone DELETE journal mode, integrity-checked and
foreign-key-checked. The resulting SHA-256 and length are verified before
and after atomic exclusive hard-link publication; an existing destination
is never replaced. Windows does not verify directory-entry fsync semantics;
Linux uses directory fsync. Restore checks the supplied snapshot digest
and only creates a new restored fixture file; it never replaces the source
database or backup. No row contents, path values or SQLite exception text
appear in results, only digest, size and fixed errors.

Run tests in a dedicated local temp directory using the prepared Python
environment: python -m unittest discover -s server/tests -p test_deploy_backup_fixture.py

For actual VPS acceptance, separate approved work remains: an operational
backup schedule; least-privileged service account; encrypted private
off-host storage within the intended jurisdiction; secure key backup and
rotation separate from database; pinned digest/retention with verification;
recovery-point and recovery-time objectives; quiesced restoration to a
separate Linux environment; real startup/entitlement/fiscal verification
and documented recovery runbook. Do not copy a live SQLite main file
without its WAL, do not overwrite a real DB with this fixture, and do not
publish backups, hashes or confidential database records in GitHub.
