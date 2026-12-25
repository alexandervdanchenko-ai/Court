# VPS synthetic standalone SQLite backup acceptance

Base `ccbc163e03fbf0c6d2a0e56a694afe4e9a1ac69a`, tree
`e3263ce380e31d9e44d88c309fce5abf09aa663b`. This remains a
development-only marked fixture; it is **not a production backup utility**.

## Defect and corrected invariant

The previous backup/restore treated the main file alone as a standalone
artifact. An orphan sidecar (`-wal`, `-shm`, or `-journal`) at the target
or attached to a previously hashed backup was not rejected. Three baseline
reproductions accepted orphan backup target, orphan restored target, and
orphan restore source, despite the unverified sidecar remaining present.

The live synthetic source still uses SQLite online backup, reads committed
WAL pages, and produces a standalone SQLite database. Restore now:
- requires matching externally supplied fixture digest and no auxiliary
  sidecars, including broken links;
- stages a separate exclusive private byte-exact copy, verifies source/copy
  identity and digest, and only opens that independent copy immutable so
  later auxiliary files on the original cannot become part of the restore;
- checks identity, digest and sidecar absence near the exclusive publication
  boundary, verifies integrity and foreign keys; refuses competing targets;
- anchors its own publication inode on Linux until final checks/rollback.
  A late replacement can reuse an unretained inode number, so simply
  comparing a previously saved number is not adequate. A replaced foreign
  target or orphan sidecar must not be deleted. Without retained identity,
  cleanup that cannot prove ownership fails closed rather than guessing.

The latter late-replacement test initially reproduced inode reuse and a
foreign sentinel was incorrectly deleted by the intermediate candidate.
Retaining the original inode through publication fixed that test. No test
uses production paths or actual credentials. Windows behavior of the new
publication path is not native-verified; this gate targets Linux VPS.

## Exact synthetic native evidence

Linux effective uid 1000, Python 3.12.16, SQLite 3.55.0; no provider,
systemd activation, network, real key or production database. Exact 36-file
source subset from the parent commit; all unchanged blobs and both changed
blobs checked before and after the test. Final **25 exact unittest tests
passed, zero skipped**: 20 backup (10 prior, 10 new), 5 POSIX metadata.
New tests cover ordinary/dangling sidecars, source mutation and sidecar races,
publication collision, target replacement (including after scratch unlink),
directory sync failure, and preserving committed uncheckpointed WAL.

- Baseline reproduction SHA-256:
  `fc73823611b1cc8916a9ce4ff7dd00e5fb5538485134b944e938abbe6614fba9`.
- Intermediate late-replacement regression SHA-256:
  `d6c3e0959b4eb8ce3d55f1322c365a7174274cdb55c21b0a9e46463e08d8111a`.
- Final passing Linux log SHA-256:
  `fa4d033ede19f6344e2ac6aa50b8a895c5d6d309b02dc7ff6907b876362472d4`.
- Final changed fixture blob:
  `4c1f54855648cb9ecd70d85243ff9c8e0d15d02c`.
- Final changed test blob:
  `49bbf5beb76a97de76c133f1c6012ba3d028e881`.

## Future production operational gate (not implemented)

Before accepting real customer entitlements, explicitly approve the VPS
backup/restore policy and isolated paths. Use a consistent SQLite online
snapshot including WAL, never a raw main-file copy while live. Separate
backup access from service write access, restrict directory/file permissions,
verify identity, integrity, FK state and a trusted independent checksum
manifest before declaring a backup restorable. The last known-good backup
must remain until a successor and an isolated restore have been verified.
Restore into a new isolated database, verify licensing/account invariants
and no duplicated payments; only then consider a controlled service stop
and atomic promotion with rollback. Separate signing-key recovery rights
from account database backups. Do not print account data, password hashes,
token hashes, key bytes or provider contents.

Off-host copies, encryption/access control, retention, recovery point/time
targets, monitoring, periodic restore drills and operator authorization have
not been provisioned or verified. They are distinct from this synthetic
marker-gated tool and require a separately approved implementation.
