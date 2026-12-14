#!/bin/bash
# Some PyObjC parts (CoreMedia on Intel Macs) load Apple's Swift libraries through
# "@rpath/libswift*.dylib". PyInstaller rewrites the search paths of every library it
# collects and drops /usr/lib/swift, where macOS keeps them, so they fail to load.
# Put that path back on each such file, then sign the app again (ad hoc, no Apple ID).
#   packaging/fix_mac_swift_rpath.sh "dist/Live Translate Captions.app"
set -euo pipefail
app="$1"
fixed=0
while IFS= read -r -d '' f; do
  if file -b "$f" | grep -q "Mach-O" && otool -L "$f" 2>/dev/null | grep -q "@rpath/libswift"; then
    if ! otool -l "$f" | grep -A2 LC_RPATH | grep -q "path /usr/lib/swift "; then
      install_name_tool -add_rpath /usr/lib/swift "$f"
      echo "added /usr/lib/swift to ${f#$app/}"
      fixed=$((fixed + 1))
    fi
  fi
done < <(find "$app/Contents" -type f \( -name "*.so" -o -name "*.dylib" \) -print0)
echo "$fixed file(s) fixed"
codesign --force --deep --sign - "$app"
