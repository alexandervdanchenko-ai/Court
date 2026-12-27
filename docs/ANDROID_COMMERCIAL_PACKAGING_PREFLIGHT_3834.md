# Commercial Android packaging preflight — exact source 3834d2f

**SOURCE ONLY / BLOCKED FOR RELEASE.** Audited exact commercial candidate
`3834d2f993913bbe05235fba2c1bac3bb1ebce80` (tree
`6b35d64ad24dba474213bcda40fb4bd440f472e9`). No APK compile, Gradle execution,
device, emulator, signing key, password, server, network activation or
distribution. This is separate from ongoing UI, pairing/relay/status and
standalone scheduler integration; do not merge on the basis of this check alone.

## Exact packaging observations

| Component | Exact evidence and state |
|---|---|
| Commercial app | `android/app/build.gradle.kts`, blob `016d55f1e78939a6f86580f732535e575ef96587`: namespace and applicationId `ru.danchenko.courtmonitor`; versionCode 1, versionName 0.1.0-core. DefaultConfig `COMMERCIAL_READER_EXPERIMENTAL=false`, `COMMERCIAL_READER_ORIGIN=""`. Applies to debug/release; no real release signing configuration here. No runtime, QR or Gradle-property override allowed for this reader. |
| Isolated preview | Only the dedicated debug-derived `agendaPreview` has suffix `.agendapreview`, debug label/suffix, disabled reader/empty origin. Overlay manifest blob `5aac754a7b7f0eeea4eb25b46560a45294594d68` removes INTERNET and both production activities, supplies only synthetic agenda launcher. No claim scope or signed production delivery from its previously tested APK. |
| Ordinary debug | Default commercial debug uses the same package identity as release (no suffix). It must not be delivered or installed over a user's real release. Consider dedicated isolated test suffix in a separately reviewed integration, not in this source-only gate. Physical device state is unknown, no uninstall/reinstall authorized. |
| Commercial manifest | Blob `b1606d5cc7dfef38c25e2f150e02582f04965918`: INTERNET only in main source; allowBackup=false, usesCleartextTraffic=false, MainActivity exported through MAIN/LAUNCHER, CommercialReaderActivity not exported. Actual merged manifest must be independently read back: libraries can introduce components or permissions. |
| Personal module | `android/personal/build.gradle.kts` `2b66e404a956a57141d1e4bd53841e23abb8a86a` plus separate `update-contract.properties` `f4a411c47b8a50c5088d50ac33ad36f691b1ee2d`: package `ru.danchenko.courtmonitor.personal`, independently pinned prior personal APK signer/hash, next personal versionCode 2. Existing public APK verifier `android/tools/verify_personal_update.py` blob `2abec4e0b2a806ab473c9aa0dbafacfa8d746ea2`; neither personal application ID nor its certificate is commercial release authority. |
| Toolchain | Version catalog `ab14014b5610dc7a9196164a0f739b1c11f8174c`: AGP 8.13.2, Kotlin 2.3.20, compile/target 36, min 26, build-tools 36.0.0, JDK target17. Gradle 8.13 distribution SHA pinned in wrapper properties `c99f97449423e41b3d152e2af4cb576b580bb390`; base test pins wrapper JAR SHA256. Core JVM dependencies pinned including BC, Kotlin serialization and jsoup. Modules :core, :app, :personal; Google/Maven Central, no dynamic project repositories. Actual local cache completeness and tool execution NOT tested here. |
| Old CI | Exact `.github/workflows/android.yml` `f805349020d0791f0080464147e1bb947a820e8d`: :core:test, :app:assembleDebug, :app:lintDebug, debug APK artifact, API35 emulator instrumentation; read-only contents. Historical validation is not a signed release, complete integrated UI or physical device test. No CI initiated. |

The personal APK verifier is reusable for public Identity metadata and SDK
parsing/inspection. Genuine missing commercial release-specific gate: known
authorized distribution signer, first vs exact prior commercial delivery,
monotonic version, exact integrated source and APK identity, release variant,
merged manifest/reader/device acceptance. The pure new
`android/tools/commercial_release_preflight.py` reuses that public Identity
type and digest/version constraints, rather than touching signing or
reimplementing APK inspection. 11 synthetic cases passed on native Python.
The metadata gate is agreement between independently verified records; a
self-declared Boolean or synthetic digest is not actual release proof.

## What must be true before one legitimate commercial APK

1. **Converge exact integrated Android source.** Incorporate independently
   tested UI, QR/relay/public-link state and scheduler candidates without
   silently losing another branch. Verify exact source inventory and branch
   lineage. Confirm real production reader authority, fixed HTTPS origin,
   feature flags and permission set only after corresponding owner/server
   acceptance; today the canonical commercial reader is deliberately off.
   Do not flip the gate just to generate a distributable binary.
2. **Preserve application identity and legitimate signer/update continuity.**
   Decide distribution channel (direct signed APK vs Play AAB/Play App
   Signing), verify exact public distribution certificate SHA256 with owner.
   Separate Android APK signing from Windows update Ed25519/publisher
   certificate and Android Keystore device-authentication keys. If first
   commercial release, confirm no prior legitimate delivered APK for this
   package; otherwise pin actual prior commercial APK package/version/byte
   SHA and signer and use exact same authorized distribution signer
   (no implicit signer rotation). A debug or personal APK is not a legitimate
   commercial baseline and a changed package ID is not a data-preserving update.
   No keystore discovery, passwords, private keys or signing invocation here.
3. **Choose release metadata.** versionCode must exceed the actual delivered
   commercial baseline, not simply increment personal/preview version. Use
   unambiguous production versionName, one reviewed release channel, and
   retain the exact approved signer identity for future updates. Current
   0.1.0-core is developmental, not a release declaration.
4. **Verify toolchain and isolated build inputs.** Approved JDK17, Gradle8.13
   and exact wrapper digest, SDK platform36 / build-tools36.0.0, dependency
   pins and offline local cache. No new Gradle/SDK installs or paid CI here.
   After source convergence, one lightweight preflight then one coordinated
   native build only, e.g. future approved `:core:test :app:lintRelease
   :app:assembleRelease` with `--offline --no-daemon --no-parallel` and bounded
   workers in the isolated build root. Never deliver `assembleDebug` or
   `assembleAgendaPreview`, or build :personal in this commercial operation.
   An unsigned `assembleRelease` success is only compilation; final local
   owner-controlled signing and independent public certificate inspection
   remain separate approvals. No release commands executed by this audit.
5. **Observe actual final signed APK**, not just task output. Use the existing
   read-only Android SDK inspection pattern (`apksigner verify --print-certs`,
   `aapt2 dump badging` and actual merged AndroidManifest inspection), exact
   regular file byte count/SHA and public distribution cert, before accepting.
   Check exact package, version, nondebuggable/nontestOnly, SDK, backup and
   cleartext flags, launcher, all merged permissions/exported components,
   release reader flag and exact courtmonitor.ru HTTPS origin from the
   accepted artifact/source pin. Confirm any extra permission or component is
   justified by a real implemented user-facing feature; e.g., CAMERA only
   with actual QR scanning and permission denial handling, notification or
   scheduler permissions only if feature requires them. The source-only
   gate rejects broad storage, contacts, SMS, device identifiers, location and
   package enumeration; never add them merely to make a test pass.
6. **Actual device acceptance** still pending. Test clean installation on a
   disposable approved device/profile, then upgrade from exact same-signer
   legitimately delivered baseline or an explicitly approved controlled
   release baseline without deleting data. Confirm permission refusal,
   data preservation, background/foreground transitions, measured QR and
   sync, standalone monitoring, real commercial account/license/expiry,
   and Android source/device capability. minSdk26 is declared, while the
   separate `docs/ANDROID_DEVICE_PROOF_ACCEPTANCE_CONTRACT.md` gates
   Curve25519 device path API>=33 (actual provider acceptance required).
   Do not assume API26-32 supports that path; review negotiated support or
   minimum SDK before release. Do not silently downgrade device proof.
7. Only then obtain exact owner's distribution approval for current
   signed APK / channel. Retain source, version, immutable artifact/hash,
   verified certificate and acceptance report. Keep preview APK outside
   production download and do not touch current installed personal program.

Official references:
- [Android signing and distribution signer continuity](https://developer.android.com/studio/publish/app-signing)
- [Build variants, debug/release and application ID](https://developer.android.com/build/build-variants)
- [Public APK signature verification](https://developer.android.com/tools/apksigner)
- [AGP and supported API tool versions](https://developer.android.com/build/releases/about-agp)


### Exact native merged manifest evidence (d0378fa, compile-only)

The independently compiled d0378fa release produced the decoded merged manifest
fixture `tests/fixtures/android/commercial_release_merged_manifest_d0378fa.xml`
(SHA-256 `1012ecf25111b3aa600ef0ed855f7704f6f260d53f280df39f64ca424b939d9d`).
It contains the launcher and the AndroidX ProfileInstallReceiver (exported,
permission android.permission.DUMP, enabled true, directBootAware false), with
exactly the INSTALL_PROFILE, SKIP_FILE, SAVE_PROFILE and BENCHMARK_OPERATION
profileinstaller actions; the reader and startup provider are not exported.
No JobService is registered. SDK minimum remains 26, target 36. The fixture
represents genuine compile-only output, not a released or signed APK.

The preflight now requires precisely the two reviewed exported components and
the exact typed receiver record in both independently checked review and APK
facts. The bounded decoded manifest evidence extractor checks explicit export,
unique component names, exact receiver attribute and single-action filter
shape. No extra exports, missing receiver protection, added/altered actions or
other receiver filter payloads can be admitted just by matching a checklist.
Removal/change of this reviewed dependency receiver requires a revised contract.
The extractor is not authentication: the actual APK's signer, provenance,
manifest evidence, enabled production reader/origin and physical-device
acceptance still must be independently verified. Current release BuildConfig
reader=false and empty origin remain unchanged; no APK has been assembled.
