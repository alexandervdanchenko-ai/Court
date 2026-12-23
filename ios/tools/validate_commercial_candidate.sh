#!/usr/bin/env bash
# Manual, unsigned validation only. Run on a disposable checkout on a Mac.
# Does not enroll, sign, create an IPA, submit, or configure a payment service.
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This validation requires macOS and Xcode; it cannot run on Windows/Linux." >&2
  exit 2
fi
command -v xcodebuild >/dev/null
command -v xcrun >/dev/null
command -v swift >/dev/null
command -v xcodegen >/dev/null

xcode_version="$(xcodebuild -version)"
if ! [[ "$xcode_version" =~ ^Xcode[[:space:]]+([0-9]+)(\.|$) ]] || [[ "${BASH_REMATCH[1]}" -lt 26 ]]; then
  echo "Xcode 26 or newer is required for the App Store candidate." >&2
  exit 2
fi
sdk_version="$(xcrun --sdk iphoneos --show-sdk-version)"
if ! [[ "$sdk_version" =~ ^([0-9]+)(\.|$) ]] || [[ "${BASH_REMATCH[1]}" -lt 26 ]]; then
  echo "The iOS 26 SDK or newer is required." >&2
  exit 2
fi

ios_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
build_dir="$(mktemp -d "${TMPDIR:-/tmp}/courtmonitor-ios-commercial.XXXXXX")"
echo "Unsigned, local validation output: $build_dir"
echo "$xcode_version"
echo "iOS SDK: $sdk_version"
swift test --package-path "$ios_dir/CourtCore" --scratch-path "$build_dir/core-tests"

cd "$ios_dir"
xcodegen generate --spec project.yml
xcodebuild -project CourtMobile.xcodeproj -scheme CourtMobileCommercial -configuration Release \
  -sdk iphoneos -destination 'generic/platform=iOS' -derivedDataPath "$build_dir/derived" \
  CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO CODE_SIGN_IDENTITY="" COURT_PERSONAL_ORIGIN="" build

app="$build_dir/derived/Build/Products/Release-iphoneos/CourtMobileCommercial.app"
test -f "$app/CourtMobileCommercial"
test "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$app/Info.plist")" = "ru.danchenko.courtmonitor.personal"
test -f "$app/PrivacyInfo.xcprivacy"
/usr/bin/plutil -lint "$app/PrivacyInfo.xcprivacy"
echo "Unsigned commercial candidate compiled. Not an App Store distribution build."
echo "Privacy declarations, signing, production origin, on-device tests and Apple review remain required."
