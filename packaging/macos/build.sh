#!/bin/bash
# Build a standalone app and drag-to-Applications DMG. No user data is opened.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "This build targets Apple Silicon macOS." >&2
  exit 1
fi
MODE="${1:---local}"
if [[ "$MODE" != --local && "$MODE" != --release ]]; then
  echo "Usage: packaging/macos/build.sh [--local|--release]" >&2
  exit 2
fi
if [[ "$MODE" == --release ]]; then
  : "${ONIGIRI_SIGN_IDENTITY:?Set a Developer ID Application identity}"
  : "${ONIGIRI_NOTARY_PROFILE:?Set a notarytool keychain profile}"
fi
export UV_CACHE_DIR="${UV_CACHE_DIR:-${TMPDIR:-/tmp}/onigiri-uv-cache}"
export PYINSTALLER_CONFIG_DIR="${PYINSTALLER_CONFIG_DIR:-$ROOT/build/pyinstaller-cache}"
uv sync --locked --extra desktop --group desktop-build
.venv/bin/python packaging/macos/icon.py
.venv/bin/python -m PyInstaller --noconfirm packaging/macos/Onigiri.spec
APP="$ROOT/dist/Onigiri.app"
[[ -d "$APP" ]] || { echo "Onigiri.app was not produced" >&2; exit 1; }
# Check from outside the checkout, with no source paths on the Python environment.
.venv/bin/python packaging/macos/verify_bundle.py "$APP"
CHECK_HOME="$(mktemp -d "${TMPDIR:-/tmp}/onigiri-bundle-check.XXXXXX")"
MOUNTED=false
detach_check() {
  # macOS can hold a just-checked volume for a moment (Spotlight, scans of the
  # binaries just run). Retry, then force: it is a read-only throwaway mount.
  for _ in 1 2 3 4 5; do
    hdiutil detach "$CHECK_HOME/mounted" && return 0
    sleep 2
  done
  hdiutil detach -force "$CHECK_HOME/mounted"
}
cleanup() {
  if [[ "$MOUNTED" == true ]]; then detach_check; fi
  rm -rf "$CHECK_HOME"
}
trap cleanup EXIT
VERSION="$(.venv/bin/python -c 'import onigiri; print(onigiri.__version__)')"
SUFFIX=local
if [[ "$MODE" == --release ]]; then
  bash packaging/macos/sign.sh "$APP"
  SUFFIX=release
else
  # Local build only. Ad-hoc signing does not establish a trusted publisher.
  codesign --force --deep --sign - "$APP"
fi
STAGE="$CHECK_HOME/image"
mkdir -p "$STAGE"
ditto "$APP" "$STAGE/Onigiri.app"
ln -s /Applications "$STAGE/Applications"
DMG="$ROOT/dist/Onigiri-$VERSION-macos-arm64-$SUFFIX.dmg"
hdiutil create -srcfolder "$STAGE" -volname Onigiri -format UDZO -ov "$DMG"
if [[ "$MODE" == --release ]]; then
  codesign --force --timestamp --sign "$ONIGIRI_SIGN_IDENTITY" "$DMG"
  xcrun notarytool submit "$DMG" --keychain-profile "$ONIGIRI_NOTARY_PROFILE" --wait
  xcrun stapler staple "$DMG"
  xcrun stapler validate "$DMG"
  spctl --assess --type open --context context:primary-signature "$DMG"
fi
codesign --verify --deep --strict "$APP"
hdiutil attach -readonly -nobrowse -mountpoint "$CHECK_HOME/mounted" "$DMG"
MOUNTED=true
codesign --verify --deep --strict "$CHECK_HOME/mounted/Onigiri.app"
.venv/bin/python packaging/macos/verify_bundle.py "$CHECK_HOME/mounted/Onigiri.app"
detach_check
MOUNTED=false
(cd "$(dirname "$DMG")" && shasum -a 256 "$(basename "$DMG")") > "$DMG.sha256"
echo "Built: $APP"
echo "Built: $DMG"
