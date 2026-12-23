# Local synthetic commercial packaging (no install)

## Verified local reference

On 23.12.2026 a manual native Windows package was built from exact private
source commit **78de6316d103bf66ed46295e7a703ece383e5a8c**. The build-only
source tree had 713/713 tracked blobs verified (including CRLF normalization
only where the resulting Git blob SHA matched). Runtime dependencies all
matched pinned versions, pip check was clean, and four Qt vendor DLL SHA-256
values matched the narrow artifact allowlist.

- Build: 0.69.3-b65178, commercial .invalid configuration, separate ephemeral
  synthetic Ed25519 public keys; no production credential or private update
  key embedded. The private synthetic signing file was deleted.
- 714 source files including generated config and 953 onedir files: zero
  secret-scan blocks. All 598 IANA tzdata zones and index/metadata matched the
  pinned package byte-for-byte; MSVC /W4 /WX launcher depended only on kernel32.
- Compiled configuration inspected as a code object without launching the EXE;
  synthetic signed archive verified, and independent wrong key/origin refused.
- ISCC produced **CourtMonitorCommercialSetup-synthetic-78de6316.exe**,
  113,956,936 bytes; SHA-256
  ade589de868c00b3d0c25c1cd2475df3ba5993980db342c1076ed77092f2fba8.
  Archive SHA-256 bb0f7f8055b18c15f0c610864ecea1ec13ec16cde0dd6b5a69e4b448cdf1481a.
  Synthetic manifest SHA-256
  2679b48575f940c07b71eade2e7b1d6518dfc26ea7d67ed35bf0860d07685042.
- The PE has no Authenticode certificate, the internal first-install trust
  envelope is synthetic and time limited. This was **not installed or
  launched**. It does NOT include later cross-instance or design changes.
  Do not deploy or distribute this artifact.

A coordinator-only import-cache bug initially made archive verification use
the previous generated configuration even though explicit verification passed.
A fresh Python interpreter confirmed the actual compiled and signed artifact.
The new helper invokes generation and every signature-sensitive operation in a
fresh process, rather than weakening verification or patching trusted keys.

## Reproducible command

Use an exact committed native Windows Git checkout of the chosen integrated
candidate, not the user's installed pilot, and a new simple ASCII build root
outside that checkout. No network, Git fetch, package installation, real user
profile, production key, service or installer execution is part of this helper.
A source-only export is accepted only with an external exact inventory and
an independently trusted GitHub **commit/tree association** (below). A plain
manifest or local folder without the root-tree proof is not accepted. The
ordinary Git checkout mode remains available.

Read-only preflight (no output tree):

    python tools/packaging/synthetic_commercial_build.py ^
      --source-root D:\CourtMonitor-Commercial-Build\checkout-current ^
      --expected-commit <exact-40-hex-commit> ^
      --build-root D:\CourtMonitor-Commercial-Build\synthetic-fresh ^
      --vcvars64 D:\CourtMonitor-Commercial-Build\VS2022\VC\Auxiliary\Build\vcvars64.bat ^
      --iscc D:\CourtMonitor-Commercial-Build\InnoSetup6\ISCC.exe

Run under the existing pinned Python 3.12 x64 environment. This checks exact
HEAD, clean tracked status, ordinary Git blobs, Windows path/reparse constraints,
CRLF-normalized hashes, requirements, pip check, PyInstaller and vendor DLLs,
and secret scan. Review failure rather than forcing it.

### Verified source-export mode

When GitHub gives us an exact commit and its actual root tree ID, an offline
export can be checked without a local Git clone or credential manager. Obtain
**both values independently of the inventory** from the trusted GitHub
commit/create-tree result. The inventory JSON must be outside source/build
directories and contain exactly:

    {
      "commit": "<40-hex commit from GitHub>",
      "tree": "<40-hex root tree from GitHub>",
      "files": [
        {"path": "courtmon/__init__.py", "mode": "100644",
         "sha": "<exact Git blob SHA-1>", "size": 73}
      ]
    }

Use the same command with the export as --source-root plus
--inventory <absolute external inventory.json>
--expected-tree <independently verified root tree SHA>.

The verifier reconstructs each Git directory tree object recursively (Git
byte-order sorting, exact name/mode/blob hash) and compares the root SHA with
that separately supplied trusted ID. It refuses duplicate JSON fields, unknown
records, invalid Windows names, case-fold directory aliases, file/directory
conflicts, unsupported modes, missing/extra files OR directories, reparse
points, incorrect size and blob bytes. Windows filesystem execute bits are
not Git modes; the allowed 100644/100755 modes are committed via the root-tree
hash. Raw source mode/content provenance is not inferred from timestamps.
CRLF is normalized only when the exact expected blob SHA and byte size match.

The tree proof is cryptographic content/mode provenance, **not verification
of a commit signature or of a claimed commit-to-tree mapping by itself**.
The independently verified GitHub association supplies that mapping. A
mismatch in export mode is an error, never a fallback to Git or an incomplete
copy. Preflight still makes no output folder. Compile rechecks the entire
export and copies only verified blobs into a fresh snapshot; it never
executes Git/network operations in export mode.

Only when preflight passes, coordinates with other local builds, and a package
is explicitly requested, repeat with:

    --compile --build-number <unique-1-to-65535>

This creates a NEW separate build tree, exact Git archive snapshot, synthetic
profile/cache, public-only generated settings, MSVC launcher, PyInstaller
onedir (explicit --noupx to avoid tool-dependent binary rewriting), full IANA
verification, artifact scan, signed test archive and ISCC setup file with
synthetic filename. A fresh interpreter checks actual frozen assignments,
separate update key/origin and full archive. The private ephemeral file is
created outside source only while signing, then removed. A failed gate does
not report a successful artifact; keep the directory/logs for diagnosis, use
a new root when retrying, and never run a partially produced setup.

Successful local report includes exact commit, version, build, source count,
dependency versions, hashes, byte size and PE certificate-directory presence.
Presence alone is not Authenticode verification. Secret scanning is a limited
pattern/hash gate, not a proof of absence from every packed byte or Git history.
No live dependency vulnerability database was consulted by offline preflight.

The helper's lightweight tests exercise source provenance, safe archive
paths, explicit compiler flags, isolated environment, fresh-proof assignment
verification and the default no-compile gate. The manual reference above is
actual prior native packaging evidence; any newer integrated source and the
new --noupx automation require their own native packaging run before claiming
a newly built artifact.

## Deliberately separate remaining acceptance

The commercial AppId/Start shortcut/launcher/root are fixed across real
commercial releases. They match the official commercial product and may match
an installed commercial pilot. **Never install this synthetic setup on a
working PC or over any existing pilot.** The helper does not invoke it or fake
the disposable-VM marker. Real Windows install/update/rollback/profile
isolation acceptance belongs in the explicitly disposable VM procedure
documented in COMMERCIAL_ACCEPTANCE.md. Real license server, actual
payment/fiscal policy and provider, production signing/Authenticode, and
release approval remain separate gates.
