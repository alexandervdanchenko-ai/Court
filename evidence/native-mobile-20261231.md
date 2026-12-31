# CourtMonitor — native mobile evidence, 2026-12-31

**Status: isolated verification only. Not a commercial release.** These public CI records concern reviewed source and disposable build or simulator outputs. No APK or IPA was delivered or published by these runs.

## Android

Reviewed source: `ee3a4af94a23f4dcd0ff31222a397c36a095e640` (91 files). Exact root tree `859f6ad308042f41bb0aa4549b0195832ef469d0`; Android subtree `daa15a0f8bb987f4d232d67640e8e122e72c7c8c`; canonical source inventory SHA-256 `f75027054b75835e5d2668a9521505294d3f774a92397347b8890c8c63a6559a`. The actual unsigned build used workflow head `32b46f016e593bf3c8df213a791d75c0399275e2` and workflow blob `3227b72389746b220fa67258b0fe59d6d3d0b773`. AGP 8.13.2, Gradle 8.13, Java 17, Android API 36; minimum SDK 26.

| Public Actions run | Verified result |
|---|---|
| [52958674499](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52958674499) | PASS: typed manifest verifier dry-run, exactly six tasks and seven edges. No task actions or manifest read. |
| [52963890418](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52963890418) | PASS: actual baseline compilation and surviving merged-manifest check. Manifest 3,003 bytes, SHA-256 `03bca4c9dd56d007b6e3efee9075f24b32b18c49380a203f301dde0e32e8712c`. |
| [52935671110](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52935671110) | PASS: merger-report attribution to AndroidX Startup 1.1.1 and ProfileInstaller 1.3.0; three node records, four attribute records; 33 public runtime coordinates reported. |
| [52968851643](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52968851643) | PASS: exact selected runtime-variant metadata for the two AndroidX components; no original artifact byte proof at this stage. |
| [52971266728](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52971266728) | PASS: selected offline view of the two original AAR files matched official artifact integrity metadata. This does not establish actual merger consumption or byte lineage. |
| [52973869886](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52973869886) | PASS: unsigned release assembly dry-run, 64 tasks, 155 dependency edges, one IDE listing metadata finalizer; no task actions. |
| [52975646551](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52975646551) | PASS: actual unsigned release assembly, same exact graph, binary manifest identity and provider report verified. Seven of seven CI steps successful. |

The last run produced an unsigned APK in disposable CI: **4,870,882 bytes**, SHA-256 `90940882237a2d78e2487f83089d05be34cd4f5b6d9183cf5ec93c24e280ddd4`. No artifact was uploaded or installed. This proves native assembly and the specified identity checks, not release signing, device acceptance, production connection, or merger-byte lineage.

## iPhone

Reviewed source: `a9695c03a6ec270a40f2ccbfde45919586e5e82f`. Exact root tree `330be615a12b2e62141350c0317b8ced41a8838d`; iOS subtree `4f4bb292a591e5ceb600ee19a404ec64150d6d85`. Canonical inventory: 23 files, 263,098 source bytes, 2,890 inventory bytes, SHA-256 `bc9c9b9d2cf7af801a878cdd33e1efe5a529db0959ec0d4e7bae7f41ff355e80`. The public workflows pin Xcode 26.6 (17F113), iOS simulator SDK 26.5, and a fresh iPhone 17e simulator; signing is disabled.

| Public Actions run | Verified result |
|---|---|
| [52969916925](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52969916925) | PASS: actual unconfigured commercial app in a fresh simulator; seven of seven steps and one of one named XCTest, no skips. Three tabs, relaunch, empty origin, no confirmed data or pair controls. Generated ATS false for legacy and commercial bundles; legacy runtime was not exercised. |
| [52969929743](https://github.com/alexandervdanchenko-ai/Court/actions/runs/52969929743) | PASS: separate shared-row fixture in a fresh simulator; seven of seven steps and one of one named XCTest, no skips. Four synthetic DTOs, exact display text and combined accessibility labels. |

Neither iOS run establishes actual paired production data or rendering, pixel/VoiceOver acceptance, production connection, real-device installation, signing, or App Store readiness.

## Source recovery

Recover only the exact reviewed source commit and its recorded tree, then independently compare the complete canonical file inventory before rebuilding. These public pins do not depend on a local disk backup. The disposable APK and simulator outputs were not retained, and byte-for-byte reproduction of their binaries is not established.

## Next commercial acceptance gates

1. Confirm the reviewed production configuration and the authorized HTTPS connection, normal authentication, synchronization and licensing contract. The verified Android candidate has deliberately disabled experimental access and an empty origin.
2. Perform real acceptance on separate authorized devices/profiles using non-customer test data. Verify pairing, normal operation, update identity and recovery. No simulator-only result substitutes for this.
3. Produce and verify properly signed distribution packages through the authorized release process; then approve and publish only the exact accepted package.

The records above are an evidence index, not launch authorization or a promise of availability.
