# V3 Windows x64 release packaging: isolated developer workflow

This source candidate introduces explicit V3 developer flags. No production key, signing, installer, server route or publication is authorized by this document.

## One owner signing step

1. Build the Windows x64 commercial package with the intended explicit channel (development, internal, beta or stable). The generated configuration pins product `courtmonitor-commercial`, platform `windows`, architecture `x64`, channel, existing approved update public key and exact HTTPS manifest URL. Use the reviewed `--v3-channel` option in the build-config generator. Omitting it retains legacy behavior.
2. Run local source/build tests and full native application acceptance; freeze the final ZIP. The public installer and website assets are separate artifacts, not reasons to re-sign an unchanged update.
3. The owner uses the existing protected encrypted signing-key workflow and hidden passphrase prompt once, with explicit V3 channel and ZIP-only mode. The V3 CLI requires `--v3-channel`, `--package-only` and `--v3-update-public-key` pointing to the separately reviewed public Ed25519 key pinned in the frozen client; it refuses `--package-url` and loose EXE arguments. Before asking for the owner passphrase, the CLI checks the positive bounded release build, canonical three-component version, UTF-8 notes (at most 4096 characters), 1–168 hour validity, an absent non-colliding output path, and the reviewed owner public pin distinct from the licence/dev keys. After the prompt it repeats the checks, compares the public key derived from the unlocked private key to the reviewed pin, and repeats output/pin checks after archive verification. The local V3 manifest output is exclusive and is never overwritten. The trusted manifest URL is fixed by the selected channel. The immutable package URL is derived from the exact ZIP SHA-256 and numbered release, not typed manually.
4. Full signed archive preflight verifies internal manifest and all members before an exclusive local V3 manifest file is created. The signer cannot replace an existing V3 manifest. A failed check means no new signed output; do not lower verification requirements or retry with a different key.
5. The operator validates the exact package and manifest again before any approved staging, activation, rollout changes or public distribution. These are separate release steps. The signer cannot publish.

Illustrative V3 URL structure (not a live route):

- Manifest: `https://updates.example.invalid/updates/v3/courtmonitor-commercial/windows/x64/beta/manifest.json`
- Package: same authority and prefix + `/b<build>/<sha256>/CourtMonitor-commercial-win64.zip`.

V3 preserves the existing seven-day maximum signed-envelope validity. Before a rollout can exceed that validity, a separately reviewed renewal/authorization design is required. Do not silently overwrite or re-sign the same immutable release to bypass expiration. An expired first-install package must not use historical rollback validation.

## Native Windows release gate (not performed)

- Clean Windows x64 installation under a non-admin test profile; verify NTFS exclusive links, ACLs, anti-reparse checks and stable launcher.
- Confirm generated V3 config and Windows package identity on the actual frozen executable; verify no personal profile or local working data are accessed or modified by setup.
- First setup: valid fresh V3 package; reject expired, wrong channel, wrong/mutated package, conflicting profile/pointer; verify late failure preserves inactive history for separate approved recovery.
- Update installed signed V2 test fixture to V3 only through the approved transition release. Existing b65217 V2 client must not be sent V3. Validate signed fresh downloads, strict increasing builds, expiry, full file integrity, rollback from protected history, and forward recovery.
- Verify no unexpected network endpoints, no file recreation or migration of real data, no CLI changes for legacy releases, and no loss of existing settings.
- Verify actual Windows Authenticode independently of update-manifest Ed25519; do not equate them or disable SmartScreen.

Passing source/synthetic tests does not establish native or production readiness. No existing public installer, update route or client is changed here.
