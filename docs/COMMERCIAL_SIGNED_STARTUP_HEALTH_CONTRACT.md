# Commercial signed startup-health recovery: gated contract

Status: synthetic proof only. No production launcher, main.py, update
activation, IPC name, persistent record or automatic recovery is changed.
The pure fixture permit is deliberately not accepted by any updater.

## Why a separate supervisor is required

Current commercial_install.activate verifies signed archive/installed files,
validates compatibility and backup, and switches the current pointer last.
ui_maintenance drains workers and exits the old process after spawn. The C
commercial launcher and layout.startup_guard deliberately disable unsigned
legacy previous-pointer fallback. A spawned successor is not proof of a
healthy successor. Re-enabling legacy fallback would violate signed updates.

## Future native implementation contract

1. Before switching, a trusted controller verifies vendor-signed target and
   previous history, executable/manifest/archive identity, private root,
   expected current pointer and completed consistent backup. Persist a
   protected single-attempt ledger tied to this update, not merely a mutable
   success file beside an executable. A restart/crash must not reset attempts.
2. Launch through the stable signed supervisor and retain an actual process
   handle. Check image path, signed executable digest, PID and creation FILETIME.
   Use a private one-use local IPC endpoint/handle, same user/token/logon and
   observed peer process binding. Never put the health key in argv, environment,
   ordinary mutable file or log. Existing synthetic native IPC peer fixture is
   relevant evidence, but production authentication is not yet implemented.
3. The successor must verify its active signed history, open and validate its
   DB, and reach the actual GUI event loop (including a valid license-lock
   screen, if applicable). Before health confirmation, keep mutation admission
   closed and perform only explicitly safe, compatible startup steps. No
   monitoring, sync, case edit, or external action before the health gate.
4. A random per-attempt key and challenge authenticate health-OK; use monotonic
   deadline and one response. Failure/timeout alone is not authorization to
   kill the successor, silently restore a DB, or switch the pointer.
5. If the exact successor demonstrably exited with a verified startup failure,
   allow at most one recovery attempt. Acquire exclusive GUI and maintenance,
   confirm current/previous pointer still match the plan, validate previous
   vendor-signed archive/installed files and rejected status, verify target
   signed history and original backup, verify current DB is backward-compatible
   and no user mutations occurred before health, make a fresh verified backup.
   Consume the protected attempt before the real signed rollback. Call only
   commercial_install.rollback with exact expected tuple, existing
   compatibility and backup checks, and reverify resulting signed history.
6. If any evidence is missing, a process is still live, startup failed due to
   environment/license/user exit, schema incompatible, backup damaged, or
   rollback fails, stop. Keep both versions and both backups. Present a signed,
   explicit recovery route rather than reverting data. Never silently restore
   older DB over post-update data. A second startup failure after automatic
   rollback also stops; no downgrade chain.

## Canonical startup proof

HMAC-SHA256, key exactly 32 random bytes. Message concatenation:

- ASCII domain courtmon-commercial-startup-health-v1 followed by zero byte;
- attempt ID 16 bytes and scope identity SHA256 32 bytes;
- previous then target version identity: unsigned 16-bit big-endian ASCII VID
  length, VID, signed envelope digest, archive digest, executable digest
  (each SHA256 32 bytes);
- pre-switch backup digest 32 bytes;
- launched PID unsigned 32-bit big-endian and process creation FILETIME
  unsigned 64-bit big-endian, then observed image digest 32 bytes.

Fixed independent known vector included in tests. The key, process identity
and readiness must come from verified native observation: a caller-provided
boolean or proof by itself is not production authorization. Fixture uses
bounded monotonic timeout (default 90 seconds, testable max 300), accepts
health once, denies late/replayed/incorrect peer/version proofs, and consumes
one synthetic recovery permit before action.

## Native evidence

Windows Python 3.12: 13 pure contract checks plus 3 real existing signed
archive/SQLite *synthetic* bridge checks passed. The bridge exercises the
actual signed history verifier and rollback primitives with synthetic keys,
synthetic signed previous/target archives, fake process identity and
isolated SQLite. It confirms exact signed previous pointer and rejected target,
DB bytes and pre-switch backup preserved, tampered prior archive denied even
after fixture permit, incompatible schema blocks without overwriting data.
No EXE launch, actual installer, license key, registry or real database used.

Still required: protected durable supervisor ledger, native private challenge
delivery with peer/image verification, real startup readiness and admission
gate, crash classification, native process-exit/GUI-lock/maintenance proof,
actual first-install/update/rollback acceptance in isolated Windows.
Do not connect this fixture directly to a release or enable automatic recovery.
