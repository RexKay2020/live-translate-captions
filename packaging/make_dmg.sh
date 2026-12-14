#!/bin/bash
# Make a Mac disk image (.dmg): the app, a shortcut to Applications, and the first-open guide.
#   packaging/make_dmg.sh "dist/Live Translate Captions.app" dist/LiveTranslateCaptions-1.0.4-Mac-AppleSilicon-Small.dmg
set -euo pipefail
app="$1"
out="$2"
here="$(cd "$(dirname "$0")" && pwd)"
stage="$(mktemp -d)"
ditto "$app" "$stage/$(basename "$app")"
ln -s /Applications "$stage/Applications"
cp "$here/mac/How to open the first time.txt" "$stage/"
rm -f "$out"
# ULFO = LZFSE compression (macOS 10.11+): small and quick to open
hdiutil create -quiet -volname "Live Translate Captions" -srcfolder "$stage" -fs HFS+ -format ULFO -ov "$out"
rm -rf "$stage"
ls -l "$out"
