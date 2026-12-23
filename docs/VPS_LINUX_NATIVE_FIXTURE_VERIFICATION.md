# Native Linux VPS fixture verification

Verification of the exact source at
256d1ea0c8c62a6423c2e00fe594ae814c337fb7 (Windows-tested VPS preflight and
SQLite rehearsal) on a managed Linux test machine:

- Python 3.12.16; SQLite 3.55.0; systemd-analyze 257.
- Source blobs for preflight, backup, their test files, systemd template
  and licensing storage schema matched that GitHub commit by SHA.
- Existing twenty offline tests passed on Linux, including SQLite
  backup, committed WAL, integrity/foreign-key validation, restored
  fixture, digest and atomic exclusive publication. No real data.
- Four additional Linux-specific tests exercise actual mode bits,
  lstat file type, symlinks/hardlinks, private fixture restrictions and
  the actual CLI's rejection of a non-service user. Only the service
  role label and root-owner UID for five directory roles are modeled;
  no service accounts are created on a shared test machine.
- The exact unit was copied to a temporary .service file and checked
  using systemd-analyze verify --recursive-errors=no. A plain check
  reported only the missing intended deployment executables. An
  isolated temporary mount namespace with nonfunctional executable
  stubs at these two expected paths returned exit 0. No service was
  installed, enabled, started or executed. This is unit syntax
  verification, not real Gunicorn/systemd runtime acceptance.

For a real Russian VPS, still verify actual root-owned directories and
private signing material, service account creation, target filesystem
permissions/ACL, TLS/DNS, firewall and network exposure, operational
backup schedule with encrypted isolated storage, real service startup
and a rehearsal on a separately authorized deployment. Do not copy
credentials, real backups or personal data into the repository.
