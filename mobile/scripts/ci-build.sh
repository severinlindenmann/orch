#!/usr/bin/env bash
# Builds the app and its tests for the phone suite on CI (mobile.yml), into mobile/build/Products. The build job hands
# that folder to the test jobs; a test job that finds no build there runs this itself (ORCH-4972).
#
#   ci-build.sh <name of the iPhone simulator>
set -euo pipefail
cd "$(dirname "$0")/.."
SIM_NAME="$1"
# this Mac's runner has it already (its user cannot run brew)
command -v xcodegen >/dev/null || brew install xcodegen
xcodegen generate
# this Mac's runner: one xcodebuild at a time with the helpers (scripts/mac-runner/lock.sh, ORCH-1125)
LOCK=""; [ -n "${ORCH_MAC_RUNNER:-}" ] && LOCK="bash ../scripts/mac-runner/lock.sh run xcode ci-$GITHUB_RUN_ID --"
# Not CODE_SIGNING_ALLOWED=NO: without the ad hoc identity the app has no Keychain in the Simulator.
XB=(-scheme OrchMobile -destination "platform=iOS Simulator,name=$SIM_NAME" -derivedDataPath build/dd
  CODE_SIGN_IDENTITY=- CODE_SIGNING_REQUIRED=NO DEVELOPMENT_TEAM= CODE_SIGN_STYLE=Manual)
red() { grep -E ":[0-9]+:[0-9]+: error:|error: " xcb.log | sort -u | head -60; tail -60 xcb.log; exit 1; }
# shellcheck disable=SC2086  # the lock is several words, or none
build() { $LOCK xcodebuild build-for-testing "${XB[@]}" > xcb.log 2>&1; }
rm -rf build
# ORCH-3112: on GitHub's Mac xcodebuild sometimes does not find the iPhone that simctl just listed and
# started ("Unable to find a device matching the provided destination specifier" after 4 minutes, 4 Dec,
# run 47427490741; the whole job was green on its second try): the simulator service was not ready yet.
# One more try, only for that answer; every other red build is red at once.
if ! build; then
  grep -q "Unable to find a device matching the provided destination specifier" xcb.log || red
  echo "xcodebuild did not find \"$SIM_NAME\" (the simulator service was not ready): one more try"
  cp xcb.log xcb-first.log
  xcrun simctl list devices available | grep -F "$SIM_NAME" || true
  xcrun simctl boot "$SIM_NAME" 2>/dev/null || true
  sleep 20
  build || red
fi
tail -3 xcb.log
mv build/dd/Build/Products build/Products
