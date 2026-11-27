#!/bin/sh
# Wrap dist/Call Transcriber.app in a compressed .dmg with an Applications shortcut.
# Run from the repository root after PyInstaller:  sh packaging/macos/make_dmg.sh
set -eu

APP="dist/Call Transcriber.app"
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/call_transcriber/__init__.py)
OUT="dist/CallTranscriber-${VERSION}-macOS-AppleSilicon.dmg"

[ -d "$APP" ] || { echo "Missing $APP: run PyInstaller first" >&2; exit 1; }
STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT
ditto "$APP" "$STAGE/Call Transcriber.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$OUT"
hdiutil create -quiet -volname "Call Transcriber" -srcfolder "$STAGE" -fs HFS+ -format UDZO -ov "$OUT"
echo "$OUT"
