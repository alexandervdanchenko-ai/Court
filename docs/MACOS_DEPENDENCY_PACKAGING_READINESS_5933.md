# Dedicated macOS desktop dependency / packaging readiness (no installation)

Exact dedicated base `5933a22b753c1f6cce9fb909bacfce00bc4a1456`, tree `79fb9223f49e2f2e5fc03a8b4cf3cd00076ed1ae`. Read 13 exact text blobs and compared SHA to the immutable tree: 13/13 match. This document follows the static port audit and ordinary capability work; **it changes no dependencies, runtime, installer, signing, CI, Windows shipping branch or auth/trust/identity code**. Only official published documentation/release-file metadata was inspected; no package artifact fetched, installed, compiled, imported or executed, no Mac host used. Package metadata is evidence of listed artifacts, not compatibility, authenticity, activation or a tested application.

## Target choice based on exact pins

- First diagnostic: **native arm64 Apple Silicon CPython 3.12** (no Rosetta or universal2 output claim); native macOS version to be fixed in the test report. Qt6.8.1 advertises a lower bound of macOS 12: [Qt 6.8 platform matrix](https://doc.qt.io/qt-6.8/macos.html), [PySide6 6.8.1 file list](https://pypi.org/project/PySide6/6.8.1/) and Python version range >=3.9,<3.14. Qt's lower bound is not the final CourtMonitor minimum; every embedded Mach-O load command, dependency, and oldest/current OS acceptance must agree. The previous roadmap proposed evaluating macOS 13+ for future native autostart, not a released version requirement.
- **Intel / universal2 product output blocked by exact current wheel-only policy**, not merely awaiting a Mac: `cryptography==50.0.2` lists CPython abi3 macOS arm64 wheels and no x86_64/universal2 macOS wheel; upstream [50.0.2 installation platform list](https://cryptography.io/en/50.0.2/installation/) tests macOS arm64, and [50.0.2 changelog](https://cryptography.io/en/50.0.2/changelog/) records x86_64 deprecation beginning 50.0.0. `zeroconf==0.154.1` also lists the CPython3.12 macOS arm64 wheel, without an Intel or architecture-independent wheel in the observed release file list. This does not prove a source build impossible; it establishes lack of evidence for approved pinned Intel binary-only resolution. Do not silently build sdists, downgrade cryptography, skip dependencies via markers, omit security features or merge arm64 and Intel executables by hand. Separate explicit supported-dependency/toolchain decision, source-build provenance review and actual native test are needed if Intel is ever requested. Do not promise Intel or universal2 release now.
- PySide6 Addons and Essentials Mac wheels alone total about 467 MB compressed (published sizes ~302 and 165 MB); not the eventual installed size. Plan cloud/native diagnostic storage, not another D: checkout or copied SDK.

## Observed exact-release wheel labels relevant to arm64 Python3.12

| Pinned component | Observed published compatible label(s) | Limit |
|---|---|---|
| [PySide6 6.8.1](https://pypi.org/project/PySide6/6.8.1/), [Essentials](https://pypi.org/project/PySide6-Essentials/6.8.1/), [Addons](https://pypi.org/project/PySide6-Addons/6.8.1/), [shiboken6](https://pypi.org/project/shiboken6/6.8.1/) | cp39-abi3-macosx_12_0_universal2 each | Keep all four coordinated 6.8.1 in the eventual lock. Do not infer the final app is universal2. |
| [lxml 6.1.3](https://pypi.org/project/lxml/6.1.3/) | cp312-cp312-macosx_10_13_universal2 | Metadata tag only; verify actual loaded XML libraries and deployment target. |
| [cryptography 50.0.2](https://pypi.org/project/cryptography/50.0.2/) | cp311-abi3-macosx_11_0_arm64 and cp39-abi3-macosx_11_0_arm64 | Pinned arm64 artifact candidate only; Intel gate above. No secret/key operation in this diagnostic. |
| [zeroconf 0.154.1](https://pypi.org/project/zeroconf/0.154.1/) | cp312-cp312-macosx_11_0_arm64 | Native interface/network discovery not part of offline diagnostic. |
| [psutil 7.2.2](https://pypi.org/project/psutil/7.2.2/) | cp36-abi3-macosx_11_0_arm64; Intel separate cp36-abi3-macosx_10_9_x86_64 | Mac process/metric semantics not proven. |
| [grpcio 1.84.0](https://pypi.org/project/grpcio/1.84.0/), [grpcio-tools 1.84.0](https://pypi.org/project/grpcio-tools/1.84.0/) | cp312-cp312-macosx_11_0_universal2 | Need both, including actual bundled _proto and compiler; no API login. |
| [protobuf 7.36.2](https://pypi.org/project/protobuf/7.36.2/) | cp310-abi3-macosx_10_9_universal2, also py3-none-any | Check native runtime/protoc compatibility, not just imports. |
| [requests 2.34.2](https://pypi.org/project/requests/2.34.2/) | py3-none-any | Source requests[socks] extra and certifi/transitive graph must be resolved and hashed. |

The remaining direct pins in the unchanged requirements file are openpyxl==3.1.5, beautifulsoup4==4.12.3, python-docx==1.1.2, pypdf==7.4.2, websocket-client==1.8.0, qrcode==8.0 and tzdata==2026.6. Their exact complete dependency graphs, all package metadata markers, security/license review, dependency compatibility and hashes are **not yet resolved**. No availability allegation or claim that all requirements install. The published file labels above are not an approved wheelhouse or a release lock.

## Source evidence: don't modify requirements markers casually

- `requirements.txt` 16 direct pins, no markers and no full hash/transitive lock. `tools/packaging/synthetic_commercial_build.py:425-438` enforces Windows x64 Python3.12, splits each noncomment line literally on `==` and checks installed version exactly (strips extras from name). Appending PEP508 markers or hashes here without modifying that parser would break its existing invariant; no actual erroneous marker currently exists. Do not change the Windows parser or direct pins for this task. Create a separate **Mac-specific fully resolved and hashed lock** only after authorized metadata resolution.
- `.github/workflows/build.yml:30-35,97-109` and `.github/workflows/commercial-audit-test.yml:31-43,109-110,137-138` pin Windows Python3.12/PyInstaller6.11.1, bundle .ico/version-file, Windows data separators and iPhone Windows scripts. `synthetic_commercial_build.py:489-497,621-631` repeats that format plus _internal and Windows-specific artifact checks. Retain the guards; cannot run Windows builder under macOS by bypassing check_dependencies. Do not assume PyInstaller6.11.1 native Qt bundle success from Windows build. Compare a separately pinned PyInstaller native configuration with [Qt6.8 deployment tools](https://doc.qt.io/qtforpython-6.8/deployment/index.html) and [pyside6-deploy 6.8](https://doc.qt.io/qtforpython-6.8/deployment/deployment-pyside6-deploy.html) after approval. Qt's deploy wrapper may provision tooling itself; no unapproved invocation. No candidate packaging tool chosen.
- `courtmon/consultant.py:90-130` compiles user-selected local .proto on cache miss and imports grpc_tools/protoc at runtime; thus grpcio-tools is not automatically dev-only. Actual bundled _proto data and binary are required if the supported API feature is present. Synthetic unrelated proto fixture, no real customer data/cabinet/credential, no network.
- `courtmon/preload.py:20-24,69-91` attempts dynamic imports and tolerates missing libraries. A silent successful preload is insufficient as a dependency acceptance test. Do not call main/preload to probe dependencies (application side effects). `courtmon/icons.py:106` uses QtSvg, `selfproc.py:73-74` directly uses certifi, `tools/packaging/check_tzdata.py:23-30` expects Windows packaging layout. `courtmon/wifi.py` imports cryptography/zeroconf-related functionality; do not activate listeners or key-generation while testing dependencies.

## Future offline native diagnostic contract (not executed)

1. Separately approve isolated native lab and artifact preparation. No Apple account or signing needed for dependency diagnostic. Exact checkout and CPython3.12 executable architecture, selected macOS version and approved package index, package versions, metadata and source provenance must be recorded. Resolve all 16 direct pins + extras + recursive Requires-Dist/markers using native arm64 target; independently preapprove exact SHA256 for each selected artifact. Reject prerelease substitutions, unpinned entries, direct URLs, index directives, editable/pkg build/install instructions and remote/local arbitrary paths in the lock, unexpected duplicates, incompatible wheel tags, source distributions and missing dependencies. Don't claim a Linux cross-target resolver evaluates Mac environment markers correctly; native resolution authoritative. No secret values in lock/report.
2. With a *pre-existing* approved local wheelhouse and full hash lock (neither exists here), no external network (OS-level isolation plus command flags), run in disposable test user/profile, no user home datasets. Commands below are a future diagnostic, not now:

```sh
# exact previously approved native Python, lock and wheelhouse absolute paths
uname -m
sw_vers
"$PYTHON" -I -B -c 'import platform,sys,sysconfig; print(platform.machine(),sys.version,sysconfig.get_platform()); assert sys.platform=="darwin" and platform.machine()=="arm64" and sys.version_info[:2]==(3,12)'
"$PYTHON" -I -m pip --isolated debug --verbose
# Verified lock only: fully pinned/hashes, no index or URLs. No real install.
"$PYTHON" -I -m pip --isolated install --dry-run --ignore-installed \
  --no-index --find-links "$WHEELHOUSE" --only-binary=:all: --require-hashes \
  --report "$REPORT" -r "$LOCK"
```

[Official pip cross-target option semantics](https://pip.pypa.io/en/stable/cli/pip_download/), [secure installation/hash checking](https://pip.pypa.io/en/stable/topics/secure-installs/), [pip install dry-run/report](https://pip.pypa.io/en/stable/cli/pip_install/). Dry-run resolves only local artifacts and changes no installed environment; may write local reports/cache, so use disposable scope. Require native compatible tags, exact versions and hashes, audit report file references confined to approved wheelhouse, no source build, no network, no unexpected transitive package. Missing wheel/marker conflict = stop with exact failing package, not downgrade or skip.

3. Only if dependency validation passes and later authorized to prepare a disposable isolated venv, install from that same approved local wheelhouse and full locked graph (no index, binary only, hashes; no global installation), run pip check and capture pip inspect/version output. Then offline import fixture harness (not main or application preload): Python stdlib sqlite3 in :memory:, Qt Core/Gui/Widgets/Network/Svg, certifi where path, lxml etree parse tiny literal HTML, bs4, openpyxl/docx/pypdf tiny synthetic files, tzdata zone data (record actual provider), grpc_tools.protoc synthetic .proto descriptor generation and protobuf parse, psutil process info for test process only; verify cryptography package import can succeed without generating any production key, no socket opened and no real authorization. This is diagnostic only; not quantified runtime performance or actual CourtMonitor startup. Use module paths/report to prove no import from system/user Python. Qt Cocoa plugin actual display still needs native isolated Qt smoke later. No passwords, Apple credentials, real court data.
4. Only later approved separate packaging stage: choose native build tool/pin, inspect actual architecture and deployment targets of each Mach-O with `file`, `lipo -archs`, `otool -l` / `vtool -show-build`, `otool -L`; Qt Cocoa/image/SVG, runtime binary, libraries, gRPC compiler/data, certifi and timezone resources must all match arm64/min OS and not refer to developer directories. Recheck package licensing, third-party notices and component hashes. No universal2 label merely because Qt wheel is fat. This doc does not create, execute, sign or notarize a .app or .pkg. Separate P0 Keychain, active installed bundle, UID IPC, profile isolation, signed update and production authorization gates remain unchanged.

## Exact source inventory matched against base tree

| Path | Git blob SHA |
|---|---|
| `requirements.txt` | `44defaebb8323afe15dd4d0f804bff1f3705b141` |
| `.github/workflows/build.yml` | `2c57bf1229fdf3bd7962d0641c020bcf1bdfd005` |
| `.github/workflows/commercial-audit-test.yml` | `6df3ade2e5efb7c774d0f921edbbe61f411dd1b1` |
| `tools/packaging/synthetic_commercial_build.py` | `e0aee34c1c094d0c2a2a649e693e4bc8ff22047d` |
| `tools/packaging/commercial_ci_check.py` | `f0c6cac2d24283b161c98d6e68bba878997d920d` |
| `tools/packaging/commercial_ci_smoke.py` | `58d9056c8db13bbba51b9020dc75f87db5be89ef` |
| `tools/packaging/check_tzdata.py` | `c41d159f30392f7253db76d0e9b49da5dcf8a08b` |
| `courtmon/preload.py` | `77adf656e853e80b6d4d47183573efe1d4ba7b71` |
| `courtmon/consultant.py` | `ae6f038cbb3cd90c5ccb199db9877b2bb66616e0` |
| `courtmon/icons.py` | `4a4201270b1f17fcfdfbb64323ae0ac15ef6f371` |
| `courtmon/selfproc.py` | `d1e75a819c44e56962f382ce39c85a9879180160` |
| `courtmon/wifi.py` | `341368adcd2d8bcbc5f7dad30363f05418686e0d` |
| `courtmon/lazynet.py` | `624254328373d3d2d8f0eb16034e3791ba7ee91f` |
