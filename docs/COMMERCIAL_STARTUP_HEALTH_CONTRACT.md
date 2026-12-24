# Dormant signed-update startup-health contract

Scope: commercial Windows source 6b11818, tree 4c6c98b. No channel configured, no production activation,
no new launcher executable, no real update or rollback. The helper is deliberately unreferenced by production
entry points; a decision **never authorizes or executes** an update.

## Existing protections and remaining gaps

- commercial_install.activate (194–245) verifies the signed candidate and preserved archive, backup/schema
  checks, expiry, then current pointer last. rollback (250–285) independently verifies signed previous
  archive/files, schema and backup and rejects the bad version. Do not bypass these.
- updater.launch_new (282–294) verifies active history then calls spawn; ui_maintenance.Switch._finish
  (101–131) exits the old GUI after the switch even if spawn subsequently fails. A successful spawn is
  not proof that the next GUI started. commercial launcher.c (352–405) deliberately forbids unsigned
  previous-pointer fallback; layout.startup_guard (682) skips commercial.
- main.py (280–323, 350–405, 432–453) acquires the exclusive GUI lock, validates the profile and
  prepares the real local IPC, starts the DB and account gate, constructs the GUI, then emits an
  after-update toast. The toast is not a trusted health acknowledgement. A user can exit the account
  gate normally, including exit code zero; that is not evidence that the version is broken.
- ui_maintenance.begin/_poll and service.maintenance_drained already gate editors, pool/worker
  activity, ui_jobs, and the admitted operations token. The remaining coverage gap is independent
  QThread activity (ordinary quit in ui_main._quit_ready checks top-level child QThreads, commercial
  Switch._poll does not). Also no independent supervisor obtains the recovery GUI lock or repeats
  the drain check after the successor disappears. Do not infer this lock from a stale DB marker.

## Marker and evidence (no persistence implemented in this increment)

The bounded JSON marker format is courtmon-commercial-health/1: unique attempt nonce, previous/candidate
version/build IDs, exact previous/candidate signed manifest hashes and the pre-switch backup digest.
No file paths, user content, tokens, credentials or command arguments. Strict ASCII, duplicate-key
rejection, fixed fields, 2048-byte maximum, monotonic build. This is correlation evidence, not a signature
or trusted authority in its own right; a writable marker cannot authorize rollback.

Future trusted launcher/supervisor must create and atomically persist the marker before switching
current. Use ordinary local files, verified ownership/ACL, no reparse paths; write+flush+replace
under the installation lock. Re-read current/previous and signed archive digests. A crash before
activation is NOT_ACTIVATED, not a rollback. A missing, stale, malformed or mismatched marker is HOLD.
Never delete signed history or backup until resolution. Record a single recovery attempt atomically,
and refuse repeated automatic rollback from an old nonce.

A real launch must be supervised by process handle and PID+creation-time identity, not merely a PID or
the GUI itself. Bind acknowledgement to the same nonce, candidate and signed digest. READY requires
profile validation, initialized DB, exclusive GUI lock, local IPC, actual event-loop heartbeat
and real GUI mode; smoke/MCP/update helper is not READY. An account login/license gate can be a
responsive healthy UI without being paid or online. Network outage, user cancellation/normal exit,
unknown or inaccessible process state, and hangs are not a proven startup crash. Never force kill
a candidate. A known spawn failure must prove no child exists; a crash must prove the exact child exited.

Recovery eligibility requires proven no successor data write/migration, signed previous history/files,
current DB compatibility, a fresh verified backup, no pending restore/data move, exclusive recovery
GUI lock, old process exit, admitted operations idle, all workers and independent QThreads idle,
editors closed. Revalidate under maintenance and install locks before invoking existing
commercial_install.rollback with [commercial_db_schema_check, backup_before_switch] and exact pair.
The helper intentionally does not write a pointer, start a process, acquire/release a gate, restore
the pre-switch DB backup, or auto-launch the previous version. Never overwrite newer data to make a
rollback succeed.

## Integration gates before enabling automatic recovery

1. Separate signed supervisor that works even if the successor executable cannot start, with durable
   marker/crash correlation and one-shot recovery journal. Prevent forged/early/stale acknowledgement
   and PID reuse. Startup preflight must not perform an irreversible data migration or any mutation
   before proving recovery compatibility; otherwise return HOLD for manual recovery.
2. Extend commercial idle admission/drain to check all QThreads and independent workers under lock
   (no forced interruption). Resolve or reject pending restore/move and ambiguous active operations.
3. Exercise real isolated Windows launch failures (missing/corrupt candidate; crash before health;
   clean account cancellation; dead/hung processes; old lock busy; disk full; schema incompatible;
   active MCP; reparse/foreign files; power interruption before/after pointer and during recovery).
   Verify rollback preserves DB, settings and documents, rejects failed build, never starts two GUI
   processes, does not loop. Validate signed launcher/initial package/update key on test infrastructure.
4. Only after these isolated acceptance tests and signed publisher provisioning, wire automatic
   recovery. No fallback to legacy unsigned paths. This increment only adds a pure decision contract
   and synthetic tests, not automatic startup recovery.
