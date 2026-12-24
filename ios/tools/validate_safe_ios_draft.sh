#!/usr/bin/env bash
# Manual source-locked acceptance on a disposable, offline Mac only.
# No install/launch/device/signing/account/calendar access or CI integration.
set -euo pipefail
umask 077

if [[ "${1:-}" != "--compile-only" || "$#" -ne 1 ]]; then
  echo "Usage: bash ios/tools/validate_safe_ios_draft.sh --compile-only" >&2
  exit 2
fi
if [[ "$(uname -s)" != Darwin ]]; then
  echo "Mac with Xcode 26+ required; no native checks were run." >&2
  exit 2
fi
for tool in xcodebuild xcrun swift xcodegen python3 mktemp tee find; do
  command -v "$tool" >/dev/null || { echo "Missing prerequisite: $tool" >&2; exit 2; }
done

tools_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
repo_root="$(cd "$tools_dir/../.." && pwd -P)"
manifest="$tools_dir/safe_ios_draft_manifest.json"
checker="$tools_dir/check_safe_ios_draft.py"
work="$(mktemp -d "${TMPDIR:-/tmp}/courtmonitor-ios-safe.XXXXXX")"
stage="$work/src"
echo "Local evidence directory (preserved): $work"
python3 "$checker" prepare "$repo_root" "$manifest" "$stage"

xcode_version="$(xcodebuild -version)"
sim_sdk="$(xcrun --sdk iphonesimulator --show-sdk-version)"
if ! [[ "$xcode_version" =~ ^Xcode[[:space:]]+([0-9]+)(\.|$) ]] || [[ "${BASH_REMATCH[1]}" -lt 26 ]]; then
  echo "Xcode 26 or newer required" >&2
  exit 2
fi
if ! [[ "$sim_sdk" =~ ^([0-9]+)(\.|$) ]] || [[ "${BASH_REMATCH[1]}" -lt 26 ]]; then
  echo "iOS Simulator 26 SDK or newer required" >&2
  exit 2
fi
printf '%s\nSimulator SDK: %s\n' "$xcode_version" "$sim_sdk" | tee "$work/sdk.log"

public="$stage/ios/CourtPublicCore"
lan="$stage/ios/drafts/PersonalLanWire"
note="$stage/ios/drafts/PersonalNoteCalendar"
editor="$stage/ios/drafts/PersonalNoteCalendarEditor"
validation="$stage/ios/drafts/PersonalLanValidation"
graph() {
  local name="$1" path="$2"
  swift package --package-path "$path" --scratch-path "$work/graph-$name" show-dependencies --format json >"$work/graph-$name.json"
  python3 "$checker" graph "$manifest" "$stage" "$name" "$work/graph-$name.json"
}
graph CourtPublicCore "$public"
graph PersonalLanWireDraft "$lan"
graph PersonalNoteCalendarDraft "$note"
graph PersonalNoteCalendarEditorDraft "$editor"

# Host XCTest only for the three reviewed pure packages; sequential, two jobs.
# Legacy CourtCore compatibility tests require a separate reviewed run.
swift test --package-path "$public" --scratch-path "$work/test-public" --jobs 2 2>&1 | tee "$work/test-public.log"
swift test --package-path "$lan" --scratch-path "$work/test-lan" --jobs 2 2>&1 | tee "$work/test-lan.log"
swift test --package-path "$note" --scratch-path "$work/test-note" --jobs 2 2>&1 | tee "$work/test-note.log"

# Local package dependencies only; no automatic package updates, no device.
flags=(-sdk iphonesimulator -destination 'generic/platform=iOS Simulator'
       -configuration Debug -jobs 2 -disableAutomaticPackageResolution -skipPackageUpdates
       CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY=
       CODE_SIGN_ENTITLEMENTS= DEVELOPMENT_TEAM= SUPPORTED_PLATFORMS=iphonesimulator)

(
  cd "$validation"
  xcodegen generate --spec project.json 2>&1 | tee "$work/xcodegen-validation.log"
  xcodebuild -project CourtMobileWireValidation.xcodeproj -list -json -disableAutomaticPackageResolution -skipPackageUpdates >"$work/validation-list.json"
  python3 "$checker" project "$work/validation-list.json" validation
  xcodebuild -project CourtMobileWireValidation.xcodeproj -scheme CourtMobileWireValidation "${flags[@]}" \
    -derivedDataPath "$work/validation-derived" -showBuildSettings -json >"$work/validation-settings.json"
  python3 "$checker" settings "$work/validation-settings.json" CourtMobileWireValidation
  xcodebuild -project CourtMobileWireValidation.xcodeproj -scheme CourtMobileWireValidation "${flags[@]}" \
    -derivedDataPath "$work/validation-derived" build 2>&1 | tee "$work/validation-build.log"
)
python3 "$checker" compiled "$manifest" "$stage" "$work/validation-derived" validation
python3 "$checker" plist "$work/validation-derived/Build/Products/Debug-iphonesimulator/CourtMobileWireValidation.app"

# A standalone Swift package library scheme, not part of the validation app.
(
  cd "$editor"
  xcodebuild -workspace . -list -json -disableAutomaticPackageResolution -skipPackageUpdates >"$work/editor-list.json"
  python3 "$checker" project "$work/editor-list.json" editor
  xcodebuild -workspace . -scheme PersonalNoteCalendarEditorDraft "${flags[@]}" \
    -derivedDataPath "$work/editor-derived" -showBuildSettings -json >"$work/editor-settings.json"
  python3 "$checker" settings "$work/editor-settings.json" PersonalNoteCalendarEditorDraft
  xcodebuild -workspace . -scheme PersonalNoteCalendarEditorDraft "${flags[@]}" \
    -derivedDataPath "$work/editor-derived" build 2>&1 | tee "$work/editor-build.log"
)
python3 "$checker" compiled "$manifest" "$stage" "$work/editor-derived" editor
# A compiled file list alone cannot prove the conditional iOS class exists.
find "$work/editor-derived" -type f -name 'PersonalNoteCalendarEditor.o' -print0 |
  while IFS= read -r -d '' object; do
    xcrun nm "$object" | xcrun swift-demangle
  done >"$work/editor-symbols.log"
python3 "$checker" editor-symbols "$work/editor-symbols.log"

echo "Pure host tests and two unsigned generic simulator compile gates passed (no app/editor was run)."
echo "Native launch, TLS/device/editor/manual calendar acceptance, legacy compatibility, signing and App Store are still unverified."
echo "Evidence: $work"
