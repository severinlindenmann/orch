#!/bin/sh
# Make companion/mac/AppIcon.icns from icon/companion-app.svg (icon 2 "Listening ring", ORCH-3432).
# Run by hand after the SVG changes; build.sh only copies the result. macOS only (qlmanage, sips, iconutil).
set -eu
here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
qlmanage -t -s 1024 -o "$tmp" "$here/companion-app.svg" >/dev/null
mkdir "$tmp/AppIcon.iconset"
for s in 16 32 128 256 512; do
  sips -z $s $s "$tmp/companion-app.svg.png" --out "$tmp/AppIcon.iconset/icon_${s}x${s}.png" >/dev/null
  sips -z $((s * 2)) $((s * 2)) "$tmp/companion-app.svg.png" --out "$tmp/AppIcon.iconset/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$tmp/AppIcon.iconset" -o "$here/../AppIcon.icns"
echo "$here/../AppIcon.icns"
