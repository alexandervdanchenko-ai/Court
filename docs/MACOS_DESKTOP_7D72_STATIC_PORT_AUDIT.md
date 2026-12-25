# macOS desktop commercial portability audit — static only

Exact reviewed parent: `7d72ee9bfd4ad2045791bb0d5f9860be56de3a53`, tree `60deb3e580b5be7bc9ebbf1547cab17712f50892`. Roadmap commit `48c0e00fb5ffb38ba7ab87a6bc1c2533fdb7db78`, `docs/MACOS_AND_MOBILE_ROADMAP.md` blob `b30ad28a5528acd8b736eb441d46ac8fac09da2e` is byte-identical in the reviewed parent. This supplements that plan with concrete source evidence and a staged gate; **no runtime code modified**. Read 40 exact text blobs from the private repository; matched all 40 against parent tree entries. No macOS host, Qt import, dependency resolution, signed binary, Xcode, actual credentials, account/session request, database or production interaction. This is not a full transitive import audit and not an application readiness or performance result.

## Blocking findings

| Severity | Exact source / observed contract | Consequence and suggested isolated next step |
|---|---|---|
| P0 launcher | `main.py:286-307` frozen commercial startup checks `updater.commercial_current_matches()`; `updater.py:363-373` requires commercial, frozen, versioned, product root and active pointer. `layout.py:24,53-83,139-148` implements CourtMonitor.exe and versions/VID pointer. `main.py:232-235` also verifies active Windows package history on pending restore; `license.py:690-694` checks the same admission in paid operations. | A normal .app bundle is not the Windows layout. Preserve refusal; do not skip it to make a Mac window open, nor use smoke exit as proof of admission. A platform-specific active-bundle identity and trusted update-history adapter must replace this predicate in every admission path, and fail closed on moved/duplicate/wrong edition/arch/path, before any profile/lease work. |
| P0 credential | `secretstore.py:33,88-98,110-133` only regards Windows as secure; non-Windows protect/unprotect may return raw values and migration does nothing. `license.py:126-136,559-568,603-626` rejects missing DPAPI before desktop login and requires a protected prefix, roundtrip, and valid token. | Existing denial is correct; do not set available() true or use a fabricated DPAPI prefix. Mac adapter requires separately tested Keychain service/account scope, non-synchronizable local secret, stable per-install ID and account binding, keychain-locked/errors fail before network, no plaintext fallback or legacy DPAPI import, deletion/logout and restore semantics. Non-Windows source tests' historical raw behavior is not a Mac release security property. Must review every secretstore consumer (not solely account token), including SQL settings, logs, backups and sync. |
| P0 update/installation | `signed_updates.py:20` fixed channel commercial-windows-x64; `commercial_package.py` and `commercial_install.py` depend on layout; `updater.py` native pointer/ZIP/EXE rollback; latest commercial packager `tools/packaging/synthetic_commercial_build.py:426,437,489` requires Windows x64 Python3.12 and pinned PyInstaller 6.11.1. `.github/workflows/build.yml:97,108` Windows icon/version resources. Existing launcher/installer are C WinAPI/Inno Setup. | No .app/.pkg acceptance pipeline on this tree. Keep Windows build scripts, releases/latest and signature channel unchanged. Separate macOS manifest+platform+arch+bundle+minimum OS/package identifiers and independent trusted key. Reuse envelope principles, maintenance/drain and DB rollback gates, not .exe package format. Do not copy Windows installer or Win32 signed updater into Mac. |
| P0 data/IPC | `product_scope.py:20-22,50-58` chooses LOCALAPPDATA or ~/.local/share and checks lexical/resolved own root; `paths.py:70-110,113+` rejects overlapping DB paths and checks SQLite sidecars; `main.py:180-194,328-335` QLockFile/UserAccessOption; `appctl.py:161-188` POSIX temp socket path and AF_UNIX fallback. | Not a proven Mac user-specific application-support layout or UID boundary. Define absolute separate Application Support roots (personal/commercial/diagnostic), fixed app bundle distinct from writable profile and selected document destination, verify symlink/alias/sidecar cases and APFS case-folding semantics, not just normcase. For IPC prove Qt fullServerName equals native client path, same-UID permissions, socket parent and lock ownership across crashes, no stale removeServer deleting a live endpoint. QLockFile alone is not cross-user authority. |
| P1 browser/public facts | `browser.py:9-10,17-39,51-79` Windows default label, App Paths, .exe candidates, only google-chrome PATH fallback; `browser.py:96-120` explicit process + QDesktopServices fallback. `cdp.py` and `ego.py` contain POSIX branches but do not establish native installed browser identity, ownership, or actual launch. | Start with isolated public-link tests and a fake process/browser opener; verify approved native executable path (.app Contents/MacOS) without shell expansion, default URL opening, argument/redirect/loopback safety, profile ownership, process cleanup. Do not imply support for public websites until actual allowed proof. Missing native helper is unavailable, not pretend success. |
| P1 missing features | `service.py:2484-2509` autostart non-Windows false/no-op; `ui_settings.py:128,1778-1780` still reports Windows checkbox. `docsearch.py:25-28,112-114` only installs a pinned Windows комплект; `kplus_local.py:129,157-182,475` Win32 flash control; `iphone_xtool.py:127-133` Windows PowerShell path. `claude_desktop.py:34-35` has macOS config path, but no signed bundle command verification. | Capability matrix and UI disabled state with exact unsupported reason; don't enable autostart/Windows helpers or pretend checkbox took effect. Existing normal search, shared public parsers, Qt calendar, SQLite, PDF and local basic registry remain candidates for portability, not proven. Autostart optional later with user consent and native SMAppService approval; no shell hacks or login agents now. |
| P2 Qt shell | `main.py:283` Segoe UI; `ui_main.py:2590` system tray; `icons.py:151,191` ICO bundling/Segoe font. | Keep PySide6 core, use platform system font and native app icon contract in Mac adapter. Actual Retina, Russian labels, key shortcuts, Dock, tray/quit, empty tray behavior, sleep/wake and accessibility need native acceptance. |

## Dependency and build-platform gate, independently of credentials

`requirements.txt` is pinned but pinning != matching Mac wheels. It includes PySide6==6.8.1, lxml==6.1.3, cryptography==50.0.2, grpcio/grpcio-tools==1.84.0, protobuf==7.36.2, psutil==7.2.2, tzdata and Python-level libraries. No platform-specific requirements or Mac packaging tool pin observed. Exact availability/target for every wheel, embedded Qt plugin (Cocoa, image/SVG, networking), OpenSSL/certificates, grpc native binaries and Python ABI must be verified, not assumed or silently downgrade. Existing packaging copies Windows .ico/fonts and Windows helper scripts. PyInstaller/pyside6-deploy decision belongs after inspecting native output; separate build target for arm64, Intel only after independent verification. Universal 2 cannot be inferred merely from main executable architecture. No dependency installation/download or external lookup undertaken in this source-only audit. No specific missing Mac wheel alleged without evidence.

## Staged future gate (not executed)

1. **Portable isolated first:** parse exact source AST/transitive imports offline; compile only with native Python in disposable directory, not actual main entry point. Run platform-neutral SQLite/public parser/calendar fixtures without DB data, org/person account, secrets or network. Fake platform key store, paths/process/IPC for failure cases, do not add mock adapter to production. Regression assertions: existing Windows DPAPI unavailable -> no network or new bearer; Windows commercial current predicate remains strict; Windows release identity unchanged. Native adapters remain disabled until independent tests pass. No broad rewrite of UI/core.
2. **Approved native macOS diagnostic only:** isolated checkout exact future Mac adapter commit, disposable standard account, temporary synthetic HOME/profile and explicit no-network guard. Record `uname -m`, `sw_vers`, `python3 --version`; verify pinned wheels from separately approved exact lock/hash set (no installing on user machine). Check import graph, Qt Cocoa platform, Qt SVG and font fallback; run isolated harness, never commercial main with real profile. No Apple signing credentials or payment login needed for this stage. No claim real app startup if only harness starts. Do not use proprietary data or actual browsers/court calls to fix an import failure.
3. **Native gate for a future adapter:** private Keychain test service/account using synthetic secret, lock/unlock/delete and not synchronizable; cross-user and alias/socket tests; verify impossible raw settings/storage and no DPAPI bypass. Test license authority with local synthetic signed fixture only, one desktop across Win/Mac, expired/offline/drain, no rights from mobile. Profile create, backup, update/rollback, interrupted restoration with exact SQLite sidecars, Russian filenames and chosen writable directories. Confirm no authenticated server routes or real provider calls. If lock, certificate, bundle identity or permission fails, no state writes and no network.
4. **Only after explicit separate approval:** native arm64 .app packaged with permanent commercial bundle ID and /Applications/CourtMonitor Commercial.app, actual Mach-O slices, dependencies, entitlements, hardened runtime, signed developer ID Application, notarization/staple, signed Developer ID Installer .pkg; Gatekeeper clean standard user and new admin/user interaction. Verify artifact and package lineage, same installation/Dock, no Windows latest collision or Mac license/payment activation. Intel separately if supported. Exact signing/notarization and production licensing/store approval remain release gates. No build/CI/Apple credentials have been used now.

## Scope of exact static evidence
Below are 40 retrieved blob identifiers compared against the immutable parent tree (all matched). Review prioritizes exact startup, credentials, update, platform APIs and UI call sites. It does not assert all transitive imports have been audited.

| Path | Git blob SHA |
|---|---|
| `main.py` | `535ee1cf42170f03ffa8f356c7f54a2e84bdd582` |
| `requirements.txt` | `44defaebb8323afe15dd4d0f804bff1f3705b141` |
| `courtmon/paths.py` | `05f10ed2da9cef6c4d331e680f3af62d62dfce90` |
| `courtmon/build_config.py` | `3d104650e23ca4d796a9316c283dae5430fd6a8d` |
| `courtmon/secretstore.py` | `94b349d94af240fa35f4f03a56ac9b2ce6f5f235` |
| `courtmon/selfproc.py` | `d1e75a819c44e56962f382ce39c85a9879180160` |
| `courtmon/commercial_install.py` | `4a74ca1d438f8c99e407c869b93292fd5d6a133d` |
| `courtmon/resources.py` | `fb400643a2b51137c3eacb505fbbef97a5e5eebf` |
| `docs/MACOS_AND_MOBILE_ROADMAP.md` | `b30ad28a5528acd8b736eb441d46ac8fac09da2e` |
| `courtmon/product_scope.py` | `272f32633bfd09334963aa7c19768a8979537439` |
| `courtmon/layout.py` | `ef4d1654866f24cbd88dce07620969c05a764647` |
| `courtmon/license.py` | `667b130ed438f3798ca73007d33065516129f0c0` |
| `courtmon/appctl.py` | `83d306594381159e1579ceeec0d5f14b6af2bddc` |
| `courtmon/browser.py` | `dab4939357c83af5055eb429d0cb9ad512cda5a7` |
| `courtmon/ego.py` | `1c5767e82784656d034f6294eae0a71f642b4797` |
| `courtmon/docsearch.py` | `a09efa95ecefdd80d6b9546b9ba01b1961fd897d` |
| `courtmon/ui_windows.py` | `1a1fcf9af1cab7d34caa8c175d9c84bb3cd81936` |
| `courtmon/datacrypt.py` | `139de0313f05662bdb61baf8297c318db790009b` |
| `courtmon/updater.py` | `4e3030a72e0abba28115b8cd849f81889d225cfc` |
| `courtmon/cdp.py` | `76a7385ccd71b2c9e1181baf10e9670ee87a9d2e` |
| `courtmon/hotkeys.py` | `3a48d73abe8dfb5cbb72c9b8c998f23ca7e59749` |
| `courtmon/ui_main.py` | `e0fa6393991477f8ff707b48e2b2b04626c26518` |
| `courtmon/ui_settings.py` | `b85e84308a9ad9779ac7f4a07521ab39a3ae17ae` |
| `courtmon/ui_settings_extras.py` | `8bc5fc21e11fce877a205f4330ea54615a2cd4c7` |
| `courtmon/preload.py` | `77adf656e853e80b6d4d47183573efe1d4ba7b71` |
| `courtmon/kplus_local.py` | `287588433d8267a446d859a3fdeb0b0efdb19bea` |
| `courtmon/claude_desktop.py` | `f10702b050118e3938b7b1184c82e9c953db8280` |
| `courtmon/commercial_package.py` | `52474f9e6acba09d1db44cfc132477aad21e56b9` |
| `courtmon/signed_updates.py` | `effef2ea36c652af1c406aec0a65403af12d78f5` |
| `tools/packaging/generate_build_config.py` | `270d608a095d74fa93b10b184e881f3f0e0d2100` |
| `tools/packaging/synthetic_commercial_build.py` | `e0aee34c1c094d0c2a2a649e693e4bc8ff22047d` |
| `.github/workflows/build.yml` | `2c57bf1229fdf3bd7962d0641c020bcf1bdfd005` |
| `courtmon/service.py` | `d90d8dff2c53335ea1c2d528ef5d4a24193558a8` |
| `courtmon/mcp_server.py` | `1f26dca28e8072923506db1858e436993ed48b11` |
| `courtmon/ui_license.py` | `5840f2eb645058a9fa886e45cecf0b53d075720e` |
| `courtmon/ui_update.py` | `f3361bca5d98e9c8d75e36745311815887fbc156` |
| `courtmon/icons.py` | `4a4201270b1f17fcfdfbb64323ae0ac15ef6f371` |
| `courtmon/iphone_xtool.py` | `305487989785c4ccbdbaaa23e551377f671cc36a` |
| `courtmon/datamove.py` | `7510d78a779b88a2b18fd4bcea22e5be1e98fa92` |
| `courtmon/personal_cabinet.py` | `4d6d94ebbb5db9b61f4e2ba8bb48def2bcf58e0a` |
