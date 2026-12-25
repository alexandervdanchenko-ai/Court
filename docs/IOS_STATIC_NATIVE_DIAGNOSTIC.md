# Static iOS compile-readiness review (not a native build)

Exact review parent `ea18fa9b2a2b6cd4fe60ccfc7ff266caabc9bb21`, tree `372ee04bbb84f86e69ea02ee06b066724bb5be56`. One manifest correction only: standalone `ios/CourtPublicMonitor/Package.swift` requires Swift tools 6.0 (was 5.9), with explicit `swiftLanguageModes: [.v5]` to preserve the existing Swift 5 source mode. All deployment targets, source files, exact dependency revision, application targets and workflow files unchanged. No source authorization/payment/credential/transport additions.

## Verified manifest and API facts

- Exact pinned [SwiftSoup Package.swift](https://github.com/scinfu/SwiftSoup/blob/55eb40465437a832f1d1c8b633fae1ee4adac5f4/Package.swift) (raw Git blob `076d59cba1437ea1ede510e18da1f09e5db36be9`) declares tools 6.0, macOS12/iOS13 and library product `SwiftSoup`. The consumer package's declared minimum is now consistent; its iOS16/macOS13 targets unchanged. [Swift tools-version documentation](https://docs.swift.org/main/documentation/packagemanagerdocs/settingswifttoolsversion/) describes dependency resolution minimums. [Swift language mode documentation](https://www.swift.org/documentation/concurrency/) and [PackageDescription.swiftLanguageModes](https://docs.swift.org/latest/documentation/packagedescription/package/swiftlanguagemodes/) distinguish the toolchain version from the source language mode. The explicit .v5 preserves the old default; it does not lower a previously enabled Swift6 source mode or modify the dependency's own manifest.
- At the **same pinned revision**, source declarations for [SwiftSoup.parse(String)](https://github.com/scinfu/SwiftSoup/blob/55eb40465437a832f1d1c8b633fae1ee4adac5f4/Sources/SwiftSoup.swift), [Element.select/parents/children/tagName/text/attr](https://github.com/scinfu/SwiftSoup/blob/55eb40465437a832f1d1c8b633fae1ee4adac5f4/Sources/Element.swift), [Elements.array/select/remove/isEmpty](https://github.com/scinfu/SwiftSoup/blob/55eb40465437a832f1d1c8b633fae1ee4adac5f4/Sources/Elements.swift) and [Node.attr/remove](https://github.com/scinfu/SwiftSoup/blob/55eb40465437a832f1d1c8b633fae1ee4adac5f4/Sources/Node.swift) exist. This is signature-level source compatibility only, not type checking, native parser correctness or successful dependency resolution. No dependency retrieved, installed or executed. The previous branch's Xcode26 note is not a verified minimum Xcode version: the pinned manifest requires Swift tools 6.0, while actual compatible Xcode/Swift toolchain must be tested separately (the existing Xcode16.4 unsigned-app lab is not evidence that the standalone SwiftSoup dependency builds there).
- CourtCore tools5.9 still has automatic source inclusion and its `.copy("Fixtures")` test resource target. `personal_v3.json` and `shared_link_v1.json` paths and `Bundle.module` lookups align. New pure public link/receiver Swift files belong to that module without adding SwiftSoup. Standalone monitor has a local CourtCore product dependency, pinned SwiftSoup product, and inline XCTest fixtures; no UI target. No app target imports the standalone package. Existing Xcode target identities remain `ru.danchenko.courtmonitor` and `ru.danchenko.courtmonitor.personal` respectively, commercial origin empty, ATS restrictive, unsigned settings, no legacy background/Bonjour in commercial. Root `ios/Package.swift` and `xtool.yml` are legacy-only (no commercial condition); do **not** substitute xtool for commercial native acceptance. Existing asset catalog metadata points to exact `icon-1024.png` in parent tree (blob `1267524dbd65770c895f300a0bd0f06f09eee76e`); no asset/Info.plist or app identity changed. Generated Xcode plist/project files are not treated as source acceptance.

## Minimal future diagnostic sequence, separate owner approval required

Run only on a disposable, exact reviewed source checkout on an approved macOS toolchain, no real Apple account, device, server origin, signing, upload or live workflow; do not modify main or the existing manual workflow. Abort on wrong source, toolchain failure, unresolved pin or any request for signing/provisioning. Commands below are a plan, **not executed**. The first core-only stage has no external package fetch; the standalone SwiftSoup resolve is a distinct step requiring explicit approval for that pinned dependency and runner quota/cost. No version fallback or arbitrary package substitution. Report actual version/build/results, not a purported App Store eligibility.

```sh
# In exact disposable source checkout; verify the approved commit/tree first.
git rev-parse HEAD
git rev-parse HEAD^{tree}
xcodebuild -version
swift --version
xcrun --sdk iphoneos --show-sdk-version
# Choose a new private temporary scratch directory for diagnostics.
SCRATCH=$(mktemp -d)
swift package --package-path ios/CourtCore dump-package
swift test --package-path ios/CourtCore --scratch-path "$SCRATCH/core"
# Static manifest inspection only; Swift 6.0 or newer tools required here.
swift package --package-path ios/CourtPublicMonitor dump-package
# ONLY after dependency/compute approval: resolve pinned revision in scratch.
swift package --package-path ios/CourtPublicMonitor --scratch-path "$SCRATCH/public" resolve
# Inspect the generated Package.resolved and dependency checkout HEAD;
# reject unless SwiftSoup revision exactly equals 55eb40465437a832f1d1c8b633fae1ee4adac5f4.
swift package --package-path ios/CourtPublicMonitor --scratch-path "$SCRATCH/public" show-dependencies --format json
swift test --package-path ios/CourtPublicMonitor --scratch-path "$SCRATCH/public"
# Report exact dependency revision again after test; no install or app linking.
```

If a later approved unsigned app diagnostic is needed, use the existing pinned XcodeGen/checksum and exact two-scheme commands in `docs/APPLE_MANUAL_NATIVE_VALIDATION.md` / `.github/workflows/apple-native-validation.yml` as a read-only procedure on the disposable Mac; commercial origin empty, signing/provisioning/team disabled, no release/archive/export. That manual workflow stays unchanged and intentionally does not resolve SwiftSoup or link CourtPublicMonitor. The existing iOS16/macOS13 deployment targets do not establish native build or device compatibility. Real Apple enrollment, TestFlight/signature, actual device runtime, public court response parsing, independent signed phone status (separate `023b8c0c74512be0fa266880381bc5507d14b2c3` portable contract), durable authenticated PC↔phone transport and account-scoped publication remain distinct blockers. No validation of current App Store submission policies is made here.

## Limit of this increment

Only portable source/manifest/fixture checks run; no Swift, SwiftPM, Xcode, native compiler, real browser/court/Apple data, actual dependency resolution, app launch, credential access, signing, CI, upload, publish or payment. A static review cannot rule out Swift type errors or upstream source/compiler compatibility problems. Stop at this boundary until separately authorized native diagnostic.
