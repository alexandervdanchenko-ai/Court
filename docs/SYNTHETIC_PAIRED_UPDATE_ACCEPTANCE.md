# Paired signed synthetic update acceptance

A separately built 0.69.3-b65179 synthetic setup was successfully compiled from
private source 377c90f9cc8a7c8dc45baeeb40c86d77981665d8. This does not constitute
installation or update acceptance. Its ephemeral signing key has been discarded;
the corresponding successor cannot be created later with a different key.

## Host and identity safety gate

The available connected computer is the working laptop, with an existing
CourtMonitor and possible commercial pilot. No disposable Windows VM is proven.
A read-only inventory found no Hyper-V Get-VM or VirtualBox command; the other
managed computer is not a verified Windows host. Do not fabricate the marker or
run Setup on the working profile. Do not create a VM or modify system settings
without separate authorization. A fresh, disposable Windows guest must have no
personal or commercial installation, data, inherited profile override or stale
registry/Start-menu entries; no host filesystem sharing or real credentials.

The requested outward display title is «Судебный мониторинг - календарь юриста».
This is a user-facing marketing name, not a change to AppId, AppUserModelID,
launcher, installed root, update channel, manifest format or technical product
identity. Evaluate display-name migration separately after native acceptance, with
exactly one existing shortcut/uninstall record preserved. The current synthetic
package retains the existing product identity.

## Paired artifact preparation

1. Build on a trusted isolated snapshot from an exact reviewed source commit.
   Choose two distinct increasing build IDs within the Windows version range.
   Generate one ephemeral Ed25519 test license key and one separate ephemeral
   Ed25519 update key for the pair; both builds receive identical public keys and
   the same fixed license/update .invalid test origins. Never use a real license
   or update key. Keep private update key outside the source and build artifacts,
   in a restricted disposable build workspace only until both signatures exist.
2. Build each actual PyInstaller executable independently. Do not copy or rename
   the same binary as a successor. Inspect frozen config, build number/version,
   dependency provenance and source/artifact scans for both. Compile Inno Setup
   only for base; successor is the actual signed ZIP and manifest. Sign both
   manifests with the same ephemeral update key. Use fresh verifier processes
   against each build's exact frozen public config. Remove ephemeral private key
   after both signatures; on failure remove it and restart a fresh pair.
3. Run the read-only pair validator with actual manifests, archives and
   canonical public keys. Legacy v1 additionally needs its separately checked
   EXE evidence; v2 needs no loose EXE and rejects it as separate evidence.
   For v2, the individual build verifier matches the inspected compiled EXE
   locally to the authenticated ZIP's inner file manifest before Inno Setup.
   Both pairs reject changed keys, wrong test origin, reversed builds, stale or
   invalid signatures, changed bytes, wrong size/hash and reused archives.
   v1 also rejects reused EXE evidence. Mixed v1/v2 pairs are deliberately
   rejected until the base client's v2 parser capability is independently proven.
   Test fixture bytes are deliberately not compiled EXEs. The pair contract
   neither replaces individual frozen verification nor proves installation
   health. Do not claim a native pair until both real builds.
4. Only in a proven disposable Windows guest, use the existing
   commercial_ci_check.py workflow with the expected two VIDs and exact VM marker,
   offline test-only public config. Verify clean install, one Start-menu link,
   fixed AppId/AppUserModelID/root and unchanged synthetic personal sentinel,
   protected profile, lock screen, real successor activation, DB backup, signed
   rollback, pointer/history and uninstall. No production service or paid CI.
5. The separate startup-health/attempt ledger work must be integrated and tested
   before claiming automatic recovery after a failed successor startup; the old
   harness only proves explicit signed rollback. Capture test output and hashes,
   leave no private key or deployed update URL. Full native acceptance is blocked
   until the paired real builds and clean VM are available.

Existing native acceptance harness contract tests passed 28/28 against the
reviewed source without executing the real installer or using a VM marker.


For an individual synthetic compiler-only run, the optional
`synthetic_commercial_build.py --compile --package-only` selects signed v2 and
records the verified format in its build report (all ordinary preflight
arguments and build-number requirements still apply). The default remains v1.
This one-build helper discards its fresh test update key after signing; running
it twice does **not** create a matching-key pair. No production URL, key, ZIP or
loose EXE is published by either mode.
