#!/bin/bash
# PRIVATE SIMULATOR-ONLY PROPOSAL. Invoke only from a separately approved exact-source,
# standard GitHub-hosted macos-26 run with outer environment cleared:
# /usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin RUNNER_ENVIRONMENT=github-hosted \
#   RUNNER_TEMP="$RUNNER_TEMP" /bin/bash --noprofile --norc run-simulator-fixture.sh
# No production project, Apple account, device signing, real iPhone, secrets or artifact upload.
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
[[ "${RUNNER_ENVIRONMENT:-}" == github-hosted && "$(/usr/bin/uname -s)" == Darwin && "$(/usr/bin/uname -m)" == arm64 ]]
[[ "${RUNNER_TEMP:-}" == /* && -d "$RUNNER_TEMP" && ! -L "$RUNNER_TEMP" ]]
[[ -d /Applications/Xcode_26.6.app/Contents/Developer ]]
base="$(cd "$(/usr/bin/dirname "$0")" && pwd -P)"
scratch="$(/usr/bin/mktemp -d "$RUNNER_TEMP/court-ui-fixture-XXXXXX")"
/bin/mkdir -m 700 "$scratch/home" "$scratch/tmp" "$scratch/source" "$scratch/pinned-xcodegen"
native() {
  /usr/bin/env -i PATH=/usr/bin:/bin:/usr/sbin:/sbin \
    DEVELOPER_DIR=/Applications/Xcode_26.6.app/Contents/Developer \
    HOME="$scratch/home" TMPDIR="$scratch/tmp" LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8 "$@"
}
udid=""
booted=false
cleanup() {
  if [[ "$booted" == true && -n "$udid" ]]; then
    native /usr/bin/xcrun simctl shutdown "$udid" >/dev/null 2>&1 || true
  fi
  /bin/rm -rf -- "$scratch"
}
trap cleanup EXIT
native /usr/bin/xcodebuild -version | /usr/bin/grep -Fx 'Xcode 26.6'
native /usr/bin/xcrun --sdk iphonesimulator --show-sdk-version | /usr/bin/grep -Fx '26.5'
# Only four exact test-only source files, plus this reviewed driver.
native /usr/bin/python3 -I -B - "$base" "$scratch/source" <<'PY'
import hashlib, pathlib, sys
source, dest = map(pathlib.Path,sys.argv[1:])
pins = {"Sources/PersonalAccessibilityPreviewFixture.swift":{"size":23766,"sha256":"7883bf05468c0f5340677b177fb29cf9a2b966a343f949c5326cc7282ffe4f33"},"Sources/SyntheticAccessibilityFixtureApp.swift":{"size":638,"sha256":"b3b1f63f4da1c5d303613f3510aa0fb25ab000f6d186c01f3e519cb4d143fcf8"},"UITests/SyntheticAccessibilityFixtureUITests.swift":{"size":4389,"sha256":"49d83eaeef2a1d1b48e815b6ed2292db4df098c7599e1b10a771704c4df73e32"},"project.yml":{"size":1395,"sha256":"b5d87bb1afa1d3040778a2f09e28fec3f330f0f5d65dbcbeb5173bb5b57570e2"}}
entries = list(source.rglob("*"))
assert all(not p.is_symlink() and (p.is_dir() or p.is_file()) for p in entries)
assert {p.relative_to(source).as_posix() for p in entries if p.is_file()} == set(pins) | {"run-simulator-fixture.sh"}
for name, details in pins.items():
    data = (source/name).read_bytes()
    assert len(data) == details["size"]
    assert hashlib.sha256(data).hexdigest() == details["sha256"]
    p=dest/name
    p.parent.mkdir(parents=True,exist_ok=True)
    with p.open("xb") as f: f.write(data)
print("Verified exact four-file synthetic UI source")
PY
# Installed SDK in the published runner image is not evidence that a bootable
# simulator exists in this isolated job. Refuse to use a running/physical device.
if ! native /usr/bin/xcrun simctl list runtimes -j > "$scratch/runtimes.json" 2> "$scratch/sim.log" ||
   ! native /usr/bin/xcrun simctl list devices available -j > "$scratch/devices.json" 2>> "$scratch/sim.log"; then
  echo "HOLD: isolated simulator inventory unavailable"; exit 2
fi
if ! udid="$(native /usr/bin/python3 -I -B - "$scratch" <<'PY'
import json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);runtime="com.apple.CoreSimulator.SimRuntime.iOS-26-5"
r=json.loads((root/"runtimes.json").read_text())
d=json.loads((root/"devices.json").read_text())
assert len([x for x in r["runtimes"] if x.get("identifier")==runtime and x.get("isAvailable") is True])==1
matches=[x for x in d["devices"].get(runtime,[]) if x.get("name")=="iPhone 17e" and x.get("isAvailable") is True and x.get("state")=="Shutdown"]
assert len(matches)==1
udid=matches[0]["udid"];assert re.fullmatch(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}",udid)
print(udid)
PY
)"; then
  echo "HOLD: exact shutdown iPhone 17e / iOS 26.5 simulator unavailable"; exit 2
fi
# Fetch only the exact independently pinned official generator. No package dependencies.
if ! native /usr/bin/curl --fail --silent --show-error --location --proto '=https' --proto-redir '=https' --max-time 120 \
   -o "$scratch/xcodegen.zip" https://github.com/yonaskolb/XcodeGen/releases/download/2.49.1/xcodegen.zip > "$scratch/download.log" 2>&1; then
  echo "HOLD: pinned generator download unavailable"; exit 2
fi
printf '%s  %s\n' '85a9fc411a8d0c1679093b9cd56f6cc4d6b360758eb8a0819cc730e10730f63b' "$scratch/xcodegen.zip" | /usr/bin/shasum -a 256 -c -
native /usr/bin/python3 -I -B - "$scratch" <<'PY'
import pathlib,stat,sys,zipfile
root=pathlib.Path(sys.argv[1]);target=root/"pinned-xcodegen"
with zipfile.ZipFile(root/"xcodegen.zip") as z:
    for i in z.infolist():
        p=pathlib.PurePosixPath(i.filename);mode=i.external_attr>>16
        assert p.parts and not p.is_absolute() and ".." not in p.parts
        assert p.parts[0]=="xcodegen" and not stat.S_ISLNK(mode)
        assert stat.S_IFMT(mode) in (0,stat.S_IFREG,stat.S_IFDIR)
    z.extractall(target)
exe=target/"xcodegen/bin/xcodegen"
assert exe.is_file() and not exe.is_symlink()
exe.chmod(0o700)
PY
generator="$scratch/pinned-xcodegen/xcodegen/bin/xcodegen"
native "$generator" --version | /usr/bin/grep -F '2.49.1'
cd "$scratch/source"
if ! native /usr/bin/env USER=ci-synthetic "$generator" generate --spec project.yml > "$scratch/generator.log" 2>&1; then
  echo "HOLD: synthetic project generation failed (raw log not published)"; exit 2
fi
[[ -f SyntheticAccessibilityFixture.xcodeproj/project.pbxproj ]]
if ! native /usr/bin/xcrun simctl boot "$udid" > "$scratch/boot.log" 2>&1; then
  echo "HOLD: simulator boot failed (raw log not published)"; exit 2
fi
booted=true
if ! native /usr/bin/xcrun simctl bootstatus "$udid" -b >> "$scratch/boot.log" 2>&1; then
  echo "HOLD: simulator boot status unavailable"; exit 2
fi
# No code signing or physical-device destination. If XCTest cannot run unsigned,
# report HOLD; never substitute a developer account, provisioning profile or certificate.
if ! native /usr/bin/xcodebuild -project SyntheticAccessibilityFixture.xcodeproj \
    -scheme SyntheticAccessibilityFixture -configuration Debug -sdk iphonesimulator \
    -destination "platform=iOS Simulator,id=$udid" -parallel-testing-enabled NO \
    -derivedDataPath "$scratch/derived" -resultBundlePath "$scratch/result.xcresult" \
    CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY= DEVELOPMENT_TEAM= \
    test > "$scratch/test.log" 2>&1; then
  echo "HOLD: native synthetic UI build/test failed (raw log not published)"; exit 2
fi
if ! native /usr/bin/xcrun xcresulttool get test-results summary --path "$scratch/result.xcresult" > "$scratch/summary.json" 2> "$scratch/results.log" ||
   ! native /usr/bin/xcrun xcresulttool get test-results tests --path "$scratch/result.xcresult" > "$scratch/tests.json" 2>> "$scratch/results.log"; then
  echo "HOLD: native result schema unavailable"; exit 2
fi
native /usr/bin/python3 -I -B - "$scratch" <<'PY'
import json,pathlib,sys
root=pathlib.Path(sys.argv[1])
s=json.loads((root/"summary.json").read_text());t=json.loads((root/"tests.json").read_text())
assert s.get("totalTestCount")==3 and s.get("passedTests")==3
assert s.get("failedTests")==0 and s.get("skippedTests")==0
expected={"testCalendarPeriodCounts","testLongRowWidthAndDynamicTypeHeight","testReadOnlyExactRowSemantics"}
cases=[]
def walk(node):
    if isinstance(node,dict):
        if node.get("nodeType")=="Test Case":
            cases.append(node)
        for value in node.values():walk(value)
    elif isinstance(node,list):
        for value in node:walk(value)
walk(t)
assert len(cases)==3
assert {x.get("name","").removesuffix("()") for x in cases}==expected
assert all(x.get("result")=="Passed" for x in cases)
print("Synthetic simulator acceptance: 3 exact XCTest UI methods passed, no skips.")
print("Geometry/accessibility tree only; audible VoiceOver and visual clipping acceptance still HOLD.")
PY
