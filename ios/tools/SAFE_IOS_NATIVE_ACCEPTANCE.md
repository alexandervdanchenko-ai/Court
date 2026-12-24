# Safe iOS native acceptance, exact 1f03a2f source

This consolidates the separate LAN-validation and note-editor README gates without changing their source or the legacy project. The existing `validate_commercial_candidate.sh` builds an older, different device target; do not use it as a substitute. `safe_ios_draft_manifest.json` pins the 23 raw files in the five reviewed package/validation directories at commit `1f03a2fb4b75833a7b534d3592fd778289014aff` (tree `c868964ebcb074e780b21f5f3eff00115877e185`); the documentation/runner commit is a child, but compiled inputs are identical. The helper verifies their Git blob hashes and stages only those files. The public core includes the revision-bound local manual-import preview and strict local in-memory link snapshot codec. No whole working profile, documents, real case data or credentials are needed.

## Manual run on an isolated Mac (not performed)

Prerequisites already installed: Xcode 26+, iOS Simulator SDK 26+, Swift, XcodeGen, Python 3, Bash. No account/team/sign-in, package downloads, Homebrew install or network activity is part of this script. Use an offline disposable Mac environment with the prerequisites; leave Wi-Fi/network decisions to the operator. Run from a checkout containing this tool:

```bash
bash -n ios/tools/validate_safe_ios_draft.sh
bash ios/tools/validate_safe_ios_draft.sh --compile-only
```

The runner stops at the first discrepancy; no retries, two build jobs, private scratch and retained logs. It checks local SwiftPM dependency graphs (no remote packages), runs only `swift test` of the three pure packages (CourtPublicCore, PersonalLanWireDraft, PersonalNoteCalendarDraft), generates the explicit two-source simulator validation target with XcodeGen, builds generic iOS Simulator only with signing disabled, and separately builds the iOS17+ editor library via its standalone package workspace. It checks target/scheme lists, actual settings, exact compiled Swift file membership, no legacy link markers, built app identity/strict ATS/no permissions, URL handler, background or signing artifacts. The standalone library scheme procedure follows Apple's [standalone Swift package](https://developer.apple.com/documentation/xcode/creating-a-standalone-swift-package-with-xcode) and [Xcode CLI package-build guidance](https://developer.apple.com/documentation/xcode/building-swift-packages-or-apps-that-use-them-in-continuous-integration-workflows). These commands have not been tested with Xcode here. If Xcode's JSON/scheme/file-list output differs, stop and inspect logs before modifying the checker; no missing evidence is treated as success. The validation app links only public core + LAN draft; the editor links only the note projection.

## Acceptance record and remaining gates

Retain `sdk.log`, local graph JSON, three native XCTest logs, XcodeGen output, scheme/settings JSON, both compile logs, actual SwiftFileList/LinkFileList, demangled editor-entry symbol log and built validation plist from the printed evidence directory. The editor symbol gate requires the actual compiled iOS-only entry method, not just a source list or a macOS empty conditional; native linker/SDK behavior still requires inspection. A separate review of legacy CourtCore compatibility is still needed before migrating its production consumers; it is deliberately not run by this no-legacy script. Do not copy these results into a release package.

Never start a simulator/device, open the validation app or editor, create Calendar records, select a calendar, request permissions, archive, install, sign, create IPA, upload, run CI or deploy using this script. Actual native UI/accessibility, foreground lifecycle, pinned TLS before credentials, pairing/device tests, official-link tap handling, note editor Save/Cancel and native timezone precision, paid service and App Store acceptance all remain separate user-approved tests. Portable syntax/helper tests and this checklist are not native compiler evidence.
