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
# hdiutil sometimes fails at random on busy machines ("Resource busy"), so try a few times
ok=0
for try in 1 2 3 4 5; do
  if hdiutil create -volname "Live Translate Captions" -srcfolder "$stage" -fs HFS+ -format ULFO -ov "$out"; then
    ok=1; break
  fi
  echo "hdiutil failed (try $try), trying again" >&2
  sleep $((try * 10))
done
[ "$ok" = 1 ] || { echo "could not make $out" >&2; exit 1; }
rm -rf "$stage"
ls -l "$out"
