#!/bin/bash
# Sign nested Mach-O code first; PyInstaller supplies Python and native extension modules.
set -euo pipefail
APP="${1:?Path to Onigiri.app required}"
: "${ONIGIRI_SIGN_IDENTITY:?Set a Developer ID Application identity}"
: "${ONIGIRI_NOTARY_PROFILE:?Set a notarytool keychain profile}"
while IFS= read -r -d '' candidate; do
  if file -b "$candidate" | grep -q 'Mach-O'; then
    codesign --force --options runtime --timestamp --sign "$ONIGIRI_SIGN_IDENTITY" "$candidate"
  fi
done < <(find "$APP/Contents" -type f -print0)
while IFS= read -r -d '' framework; do
  codesign --force --options runtime --timestamp --sign "$ONIGIRI_SIGN_IDENTITY" "$framework"
done < <(find "$APP/Contents" -depth -type d -name '*.framework' -print0)
codesign --force --options runtime --timestamp --sign "$ONIGIRI_SIGN_IDENTITY" "$APP"
codesign --verify --deep --strict "$APP"
ARCHIVE="$(mktemp "${TMPDIR:-/tmp}/onigiri-notary.XXXXXX.zip")"
trap 'rm -f "$ARCHIVE"' EXIT
ditto -c -k --keepParent "$APP" "$ARCHIVE"
xcrun notarytool submit "$ARCHIVE" --keychain-profile "$ONIGIRI_NOTARY_PROFILE" --wait
xcrun stapler staple "$APP"
xcrun stapler validate "$APP"
spctl --assess --type execute "$APP"
