# Automatic update audit and saved-settings race guard

Source references: personal main cc95eff4374c81568424e51276fd373484556cd5
(legacy 0.69 channel); commercial reviewed source 377c90f9cc8a7c8dc45baeeb40c86d77981665d8.
This is source and synthetic Windows evidence, not a deployed update.

## What is already implemented

- Both channels default auto_update=1 and auto_install=1. The scheduler makes
  its first periodic check after roughly one minute, then every hour while the
  relevant service is running. The toggles are staged in Settings and take
  effect when saved. Manual check/install remains available.
- Personal main uses existing GitHub release assets, trusted publisher/digest,
  existing versioned/legacy install/backup and legacy launcher fallback.
  This increment does not change that channel, its authorization or rollout.
- Commercial latest/download use only the Ed25519 signed channel, HTTPS
  same-origin assets, bounded manifest validity, build monotonicity, asset
  size/SHA256 and signed ZIP package. No vendor GitHub token is used by the
  commercial signed request, and the legacy fallback is blocked.
- Commercial installation requires frozen, versioned own root, expected
  current version, maintenance token and drained UI/background work.
  commercial_install.activate verifies signed archive and candidate files,
  copy/verify preserved signed history, checks database integrity and schema
  compatibility, makes a backup, rechecks manifest expiry and switches
  current pointer last. launch verifies active signed history.
- Explicit manual signed rollback checks previous preserved signed archive,
  installed integrity, database compatibility, backup and rejected metadata.

## Confirmed bug and narrow change

A late periodic check could call _auto_update even after the user saved
auto_update=0. A downloaded commercial package waiting for an idle/editor-free
window could enter maintenance even after auto_install=0. Native mocked Qt
baseline reproduced both (two expected failures, actual update not invoked).

The commercial background result now rechecks saved auto_update. The queued
installation rechecks saved auto_install before acquiring maintenance, clears
pending automatic state and retains a notification for manual installation.
The automatic maintenance entry also independently rechecks the saved
preference before acquiring a gate and just before starting the drained
worker. Unreadable preferences fail closed. Explicit manual installation
continues with automatic=false, and personal legacy behavior remains
unchanged. Once a safe transition is actually in progress, the old UI is
disabled; do not abort a partially committed pointer switch.

## Native verification

Windows Python 3.12 / PySide6: eight new synthetic Qt tests passed, covering
late check/off, pending apply/off, notification/manual paths, unchanged
personal callback, unreadable settings, drained gate cancellation and
explicit manual transition. Two existing maintenance controllers passed.
Existing native signed update/package/activation/rollback suite: 53 checks
passed (52 in first isolated run; one tool-relative test path was corrected
inside only the fixture and signing-roundtrip passed separately). All
network requests blocked or synthetic, all keys/files/SQLite data isolated.
No installed program, real release, user data, actual update or CI touched.

## Remaining production gates

The commercial compiled defaults for UPDATE_PUBLIC_KEY_PEM and
UPDATE_MANIFEST_URL are empty unless a trusted build config supplies them:
automatic live download is not available until a chosen publisher endpoint
and update key are provisioned and a real signed release workflow verified.
Do not reuse private GitHub tokens or unsigned legacy fallback.

Commercial launcher and layout deliberately bypass the legacy automatic
startup-failure rollback. A failed successor after spawn is not a verified
healthy update; current code can exit the old process after switching.
Manual signed rollback exists if UI can open, but an approved offline signed
recovery/health handshake is needed for a successor that cannot start. Do
not claim automatic crash recovery or weaken signed history checks.
Automatic staging retention/cleanup also needs separate scoped review.
Native installer/update/restart/rollback on separate test data and real
signed release service remain required before customer acceptance.
