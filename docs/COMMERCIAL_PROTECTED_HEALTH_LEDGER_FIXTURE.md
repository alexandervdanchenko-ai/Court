# Signed startup-health protected attempt ledger (synthetic only)

No production launcher or update path calls this module. The only allowed
paths are explicit unique D:\CourtMonitor-HealthLedgerFixture-<random UUID>
directories and the native test must explicitly opt in.

A future supervisor must not reset a recovery count after its process exits.
This fixture selects a stable create-once name from the commercial fixture
domain, protected scope digest and expected signed target VID (not the nonce
or signature bytes, so a reissued manifest with the same VID cannot create
a new attempt). The DPAPI-protected payload contains edition, scope, previous
and target VID/manifest/ZIP/executable digests, pre-switch backup digest,
attempt ID, observed process identity and the one-use key. Reopening requires
the independently retained directory identity and expected complete challenge.

Native file evidence:
- Current Windows user SID, explicit protected owner/DACL (only current user,
  SYSTEM and Administrators), security descriptor supplied on directory
  creation and each file creation. Readback compares the actual owner/DACL
  OS-rendered descriptor to the required descriptor.
- Hold directory with FILE_LIST_DIRECTORY and READ_CONTROL, no delete sharing,
  check ordinary object, reparse flag, final native path, volume/file ID.
- Each protected file uses CREATE_NEW, no sharing write/delete, write-through,
  OPEN_REPARSE_POINT, ordinary single-link file, expected volume/final path,
  size bound and FlushFileBuffers. Verify actual protected ACL and identity
  before/after I/O. DPAPI must return prefix and successfully roundtrip; no
  plaintext fallback. Read only through checked handle.
- Consume creates an independently retained create-once protected tombstone
  before any hypothetical recovery. Partial/broken marker blocks retry;
  duplicate creation fails. No overwrite or deletion of attempt/marker by
  module. Verification is not an authorization; atomic consumption is the
  single-winner gate. A previously retained prepared ciphertext does not
  override the separate consumption marker.

Native Windows Python 3.12: 10 tests passed, one skipped. Includes actual
DPAPI and restrictive ACL, wrong retained directory identity, wrong nonce
and reissued same-VID manifest, valid ciphertext with inherited wrong ACL,
plaintext and hardlink, DPAPI failure leaving no record, retained partial
marker, no-delete-share directory rename denial, concurrent one winner,
simulated reopen and actual separate disposable child Python consumption
followed by denial from parent reopening. Symlink creation was unavailable
without privilege change; native reparse fixture skipped rather than widen
privileges. No real secrets, user profile directories, data, updater or
launcher touched. Tests clean only their exact own fixture files/empty dirs.

Remaining gates: native handle-relative creation, protected stable directory
identity anchor, durable authenticated storage for attempt/scope state and
monotonic progress across power loss/crash, no rollback if protected storage
is missing or unverified. DPAPI protects against another Windows user but
not a malicious process already acting as the same user. A whole-directory
rollback/deletion by that user is not prevented by this fixture; do not infer
a new authorized attempt from missing state. A trusted external monotonic
anchor or independently protected supervisor state and fail-closed recovery
are needed. Full actual launcher identity/IPC/health, mutation drain and
signed native install/recovery acceptance remain mandatory. No default
automatic rollback is enabled.
