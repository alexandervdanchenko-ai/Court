# b65210 — isolated Windows initial install / identity / uninstall acceptance

Source base: **3cc1d77f3e7f3ef5cf988cc91d8162be9308be39**, tree
734f75890b64ced940727c7d88f661965e07e7e6. This is the exact source
used to compile synthetic Windows setup 0.69.3-b65210 on 26.12.2026.
The acceptance validator is source-only; it does not install, inspect a
working PC, create a registry entry, run a subprocess, open files or call
network services. **No actual installer acceptance has been performed.**

## Immutable input and scope

| Artifact | Exact value |
|---|---|
| Setup | CourtMonitorCommercialSetup-synthetic-3cc1d77f.exe |
| Setup size / SHA256 | 118937356 / 5178b73d6ff5793e2a8e3bd593f74f784f41065b742a8018bd5d4f9a60c3068a |
| ZIP size / SHA256 | 69410768 / 0a09134405a81d2c4d89165407257e307a10ead401d9b5a2d1126b7d83b253f6 |
| Envelope SHA256 | c79cac64453ff5d3147d47753eed3e3086cc21f17f85e3f98055db70b6725885 |
| Launcher SHA256 | ad2eda5cf3bd510e5ef87c304e9df3ab5f575d132f44a0252a1436ae099cf8c2 |
| Format / channel | courtmon-update/2 / commercial-windows-x64 |
| Validity UTC | 2026-12-25T21:57:09Z to 2026-12-26T21:57:09Z |

Synthetic Ed25519 envelope verified, update/private fixture signing file
deleted, setup Authenticode certificate directory absent. Never distribute,
upload to Releases, run on the working laptop, substitute a real key or
pretend this is a commercial release. After expiry, rebuild an independently
authorized fixture; never change clock, skip freshness or bypass trust.

Existing environment inventory currently exposes only one connected desktop
(LAPTOP-FSMRVBID, the work laptop) and the Dot cloud computer. No second
Windows PC is independently visible or established as disposable. No other
computer has been attached or modified. A spare computer is not automatically
safe: obtain explicit owner approval, prove it is disposable, and snapshot it.

## Future authorized OS procedure — do NOT run on work laptop

1. Use a fresh disposable Windows x64 VM or equivalent approved dedicated
   throwaway Windows environment, local temporary user, no attached personal
   drives/profile/real records/account credentials, snapshot before changes,
   external network disconnected (loopback only if separate synthetic tests
   need it). Verify UTC real clock and full setup/ZIP/envelope hashes before
   copying the one small fixture. Keep one copy. If any requirement unknown,
   stop. The installer does run its internal verifier and after-install hook;
   "silent" does not make installation read-only.
2. Seed **only a synthetic personal-shaped sentinel** in the fresh test
   account, not the user's personal installation: root %LOCALAPPDATA%\CourtMonitor,
   dummy CourtMonitor.exe (never execute), current, fixture-data.sqlite
   containing harmless bytes, synthetic HKCU uninstall key
   {B7E3B2B4-7B4E-4C2E-9E3B-COURTMON54000}_is1, Start/desktop links named
   "Мониторинг судебных дел" targeting personal root's launcher with AUMID
   Danchenko.CourtMonitor, and synthetic Run value CourtMonitor pointing
   to fixture launcher plus --minimized. A harmless isolated Claude Desktop
   config sentinel tests that cross-product configuration stays unchanged.
   Do not reboot or launch these dummy entries. Capture SHA256 and size of
   sentinel files; do not capture file contents. A true dual-runtime
   personal/commercial test with two approved builds is a separate gate.
3. Before install, observe both relevant uninstall keys in HKCU/HKLM
   (both registry views where applicable), exact Start shortcut on current
   user's Programs folder, desktop and Run values, ordinary non-reparse
   roots and pointer/version/trusted-package entries. Both commercial AppId
   registration, commercial links and runtime root must be absent. Snapshot
   the personal-shaped fixture. Observe only targeted synthetic entries;
   report normalized symbolic roots not the user's actual account path.
4. Only after explicit authorization and snapshot, run the exact setup
   in this disposable environment using its default first-install path.
   Keep the desktop task unchecked and avoid optional startup. If using a
   silent procedure use standard verified Inno options /VERYSILENT
   /SUPPRESSMSGBOXES /NORESTART /LOG=<isolated-path>; postinstall
   application launch is skipped in silent mode, but internal verifier
   and after-install hook still execute. Do not select auto-update or
   launch existing personal code. No network or provider access. Record
   real exit status, installer log, and actual observation. Never override
   /DIR in the positive scenario.
5. Verify target %LOCALAPPDATA%\CourtMonitor-commercial, ordinary directory
   with no reparse; exact HKCU uninstall registration
   {B7E3B2B4-7B4E-4C2E-9E3B-COURTMONCOMM01}_is1, DisplayName
   CourtMonitor — коммерческая версия, one distinct registration, no
   machine-wide duplicate. Start shortcut exactly CourtMonitor — коммерческая
   версия.lnk targets the stable root CourtMonitor.exe (not the versioned
   runtime), AUMID Danchenko.CourtMonitor.Commercial; default desktop
   shortcut absent and commercial Run value absent. Inspect actual .lnk
   target and System.AppUserModel.ID using a trusted Shell property store
   or verified Windows tool, not inferred from name/path; unreadable is fail.
   Verify launcher SHA, current exactly
   versions\0.69.3-b65210\CourtMonitor-0.69.3-b65210.exe, no previous,
   exactly one version and trusted package directory, exact ZIP/envelope SHA.
   Check no temporary/rejected/extra runtime entries. Identity observation
   must be from the OS, not merely the .iss source file. Do not enable
   autostart in this base scenario: explicit autostart enable/uninstall
   is a separate authorized runtime acceptance step.
6. In the commercial disposable root create a harmless synthetic sentinel
   named fixture-data.sqlite after successful install. Capture size/SHA.
   Using the exact registry uninstall command for this fixture only (verify
   path is inside approved disposable root), uninstall normally, no actual
   personal uninstall. Verify commercial registration/Start/desktop/Run
   entry absent, launcher/current/previous/version/trusted-package removed,
   no runtime_extra, commercial sentinel preserved byte-for-byte; commercial
   root may remain because data is intentionally retained. Reobserve
   personal sentinels, personal registration/links/Run and isolated Claude
   config exactly unchanged. No real data has been imported.
7. For three **separate restored disposable snapshots**, check refusals:
   - attempt /DIR=<synthetic personal root>; commercial installer rejects
     wrong root before changing the sentinel;
   - commercial root is a reparse/junction to a harmless owned synthetic
     target inside the VM; reject it without touching target;
   - commercial root already has current, launcher, versions or trusted
     package sentinel; reject first-install-over-existing.
   Capture normalized before/after targeted snapshot canonical SHA256
   (all relevant synthetic file hashes/identity fields), require nonzero
   exit and equality. No fixture path outside disposable scope. Restore
   snapshot after each; do not test junctions/overrides on real PC.
8. Preserve logs, exact artifact hashes, normalized evidence and snapshot
   identifiers in the isolated report. If any observation missing, different,
   unverifiable or exception occurs, BLOCK. The base identity test is not
   positive vendor Authenticode, no real payments/licenses, no updater
   acceptance. Two-build signed update/rollback, Job ownership, actual
   personal dual-runtime, optional autostart and publication are later
   independent gates; this ephemeral key cannot sign another build.

## Pure validator and reproducibility

New tools/packaging/installer_identity_evidence.py admits an exact typed
JSON record for **this b65210**; the harness has no OS APIs or IO. It uses
canonical symbolic roots, targeted registry IDs, explicit AUMID, exact
artifact SHA, real-clock eligibility, default startup/desktop policy,
pointer/ZIP/envelope identity, refusal digest matrix, and preserved synthetic
data. It refuses extra/missing fields, bool/int substitutions, duplicate JSON
keys and path aliases. Every snapshot must be independently collected by
a trusted observer. A supplied fabricated record can pass; returned status
synthetic_evidence_consistent_not_os_proof explicitly is NOT installation
proof or permission to install. No assertion about actual OS trust,
commercial financial acceptance, or other systems follows.

Run pure tests from the exact source root only:
  python -B -m unittest discover -s tests -p test_installer_identity_evidence.py -v

fixture() in that test is a teaching example of normalized evidence,
not an actual installation observation. Canonicalize link/registration
collections exactly as shown in the fixture, preserving file sentinel
ordering; unexpected records must be reported, not dropped. To validate a
real approved record, future trusted collector supplies bounded UTF-8 JSON
bytes to parse_and_validate; do not store private file contents/absolute
home paths. Source-only test uses in-memory Python fixtures, no actual
registry/filesystem/network/subprocess calls. Native Windows result here
is only pure Python tests, never run setup/uninstaller.
