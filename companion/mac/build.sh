#!/bin/sh
# Build "orch Companion.app" (ad-hoc signed; the signed and notarized build is ORCH-1195 step 5).
#   companion/mac/build.sh [out-dir]      default: companion/mac/build
set -eu
here=$(cd "$(dirname "$0")" && pwd)
out=${1:-"$here/build"}
app="$out/orch Companion.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
# objc_try.m: Objective-C exceptions from AVFAudio become a clean stop, not an abort (ORCH-3028).
obj=$(mktemp -d)
trap 'rm -f "$obj/objc_try.o"; rmdir "$obj"' EXIT
clang -O2 -fobjc-arc -target arm64-apple-macos14.2 -c "$here/objc_try.m" -o "$obj/objc_try.o"
swiftc -O -swift-version 5 -target arm64-apple-macos14.2 -framework AppKit -framework CoreAudio -framework AVFoundation \
  -framework ServiceManagement -framework EventKit -framework Carbon -framework AuthenticationServices -framework ScreenCaptureKit -framework PDFKit -import-objc-header "$here/objc_try.h" -o "$app/Contents/MacOS/orch-companion" \
  "$obj/objc_try.o" "$here/main.swift" "$here/record.swift" "$here/setup.swift" "$here/transcribe.swift" "$here/workspaces.swift" "$here/card.swift" "$here/meetings.swift" "$here/recordings.swift" "$here/settings.swift" "$here/ownservice.swift" "$here/calendar.swift" "$here/rules.swift" "$here/icon.swift" "$here/hotkey.swift" "$here/macactions.swift" "$here/macconnect.swift" \
  "$here/maccrypto.swift" "$here/macrules.swift" "$here/macrelay.swift" "$here/maclink.swift" "$here/macagent.swift" "$here/macselftest.swift" "$here/maclinktest.swift" "$here/thismac.swift" "$here/maccard.swift" "$here/macsession.swift" "$here/maccontrol.swift" "$here/macsign.swift" "$here/../../mobile/OrchMobile/MessageSignature.swift"
cp "$here/Info.plist" "$app/Contents/Info.plist"
# the app icon (icon 2 "Listening ring", ORCH-3432); icon/make-icns.sh makes it from icon/companion-app.svg
cp "$here/AppIcon.icns" "$app/Contents/Resources/AppIcon.icns"
codesign -s - --force "$app" >/dev/null 2>&1
echo "$app"
