#!/bin/sh
# TestFlight upload for orch mobile: testflight.sh <git-sha> <whats-new-file>
# Archives <git-sha> from a detached worktree, uploads with the ASC API key, waits for VALID, adds the build to the
# beta group (default "Owner") and sets "What to test". The key stays outside the repo (never copied or printed).
# Env (all optional): ORCH_REPO (git clone that holds <git-sha>, default ~/orch-dev/orch), TF_WORKTREE (default $ORCH_REPO/../.worktrees/tf),
# TF_HEAVY (wrapper for heavy commands, default: run directly), ASC_KEY_PATH, ASC_KEY_ID, ASC_ISSUER_ID, ASC_APP_ID,
# ASC_BETA_GROUP, ASC_TEAM_ID, TF_MIN_SDK (lowest iOS SDK major App Store Connect takes, default 27).
set -eu
[ $# -eq 2 ] || { echo "usage: $0 <git-sha> <whats-new-file>" >&2; exit 2; }
SHA=$1; WTT=$2
[ -f "$WTT" ] || { echo "notes file not found: $WTT" >&2; exit 2; }
WTT=$(cd "$(dirname "$WTT")" && pwd)/$(basename "$WTT")
# App Store Connect refuses builds made with an older iOS SDK (ITMS-90725: iOS 27 SDK needed from April 2027, ORCH-2960).
# Stop before a build number is taken; pick a newer Xcode with xcode-select or DEVELOPER_DIR.
SDK=$(xcrun --sdk iphoneos --show-sdk-version 2>/dev/null || true)
MIN_SDK=${TF_MIN_SDK:-27}
[ -n "$SDK" ] && [ "${SDK%%.*}" -ge "$MIN_SDK" ] 2>/dev/null || {
  echo "iOS SDK ${SDK:-not found} is older than $MIN_SDK: App Store Connect needs Xcode $MIN_SDK or later ($(xcode-select -p 2>/dev/null))" >&2; exit 1; }
echo "iOS SDK $SDK ($(xcode-select -p 2>/dev/null))"
HERE=$(cd "$(dirname "$0")" && pwd)
REPO=${ORCH_REPO:-$HOME/orch-dev/orch}
WT=${TF_WORKTREE:-$REPO/../.worktrees/tf}
HEAVY=${TF_HEAVY:-}
KEY_ID=${ASC_KEY_ID:-HVML779F7U}
ISS=${ASC_ISSUER_ID:-8f9968b2-a219-4890-8574-0822ad510d85}
TEAM=${ASC_TEAM_ID:-77D4THRYUN}
KP=${ASC_KEY_PATH:-$HOME/.appstoreconnect/private_keys/AuthKey_$KEY_ID.p8}
case $KP in "~/"*) KP=$HOME/${KP#"~/"};; esac
[ -f "$KP" ] || { echo "ASC key not found: $KP (set ASC_KEY_PATH)" >&2; exit 1; }
export ASC_KEY_PATH=$KP ASC_KEY_ID=$KEY_ID ASC_ISSUER_ID=$ISS
D=$(mktemp -d "${TMPDIR:-/tmp}/tf-XXXXXX")
# ORCH-4240: every phone release carries the feel check in "What to test", after the release's own words.
{ cat "$WTT"; echo; cat "$HERE/feel-check.txt"; } > "$D/what-to-test.txt"
WTT=$D/what-to-test.txt
[ -d "$WT" ] || git -C "$REPO" worktree add -q --detach "$WT" "$SHA"
git -C "$WT" checkout -q --detach "$SHA"
BN=$(uv run --quiet --with-requirements "$HERE/testflight-requirements.txt" python "$HERE/tf-next-build.py")
echo "build $BN from $SHA (work dir $D)"
cat > "$D/export.plist" <<E
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>method</key><string>app-store-connect</string>
<key>destination</key><string>upload</string>
<key>teamID</key><string>$TEAM</string>
<key>signingStyle</key><string>automatic</string>
</dict></plist>
E
AUTH="-allowProvisioningUpdates -authenticationKeyPath $KP -authenticationKeyID $KEY_ID -authenticationKeyIssuerID $ISS"
cd "$WT/mobile" || { echo "no mobile/ in $SHA" >&2; exit 1; }
xcodegen generate -q
BUILD="cd '$WT/mobile' && xcodebuild archive -scheme OrchMobile -destination 'generic/platform=iOS' -archivePath $D/orch.xcarchive CURRENT_PROJECT_VERSION=$BN $AUTH > $D/archive.log 2>&1 && xcodebuild -exportArchive -archivePath $D/orch.xcarchive -exportOptionsPlist $D/export.plist -exportPath $D/out $AUTH > $D/export.log 2>&1"
# The build's output goes to the logs only, so say in plain words why it stopped. Apple's answer for a part of the app
# without a profile comes before compiling (e.g. its app group is not set up on the App ID).
explain() {
  parts=$(sed -n "s/.*No profiles for '\([^']*\)' were found.*/\1/p" "$D/archive.log" "$D/export.log" 2>/dev/null | sort -u | paste -sd ' ' -)
  if [ -n "$parts" ]; then
    echo "${GITHUB_ACTIONS:+::error::}Apple has no profile for these parts of the iPhone app (App IDs): $parts. Nothing was uploaded. At developer.apple.com > Identifiers, check that each named App ID exists and that everything it uses is set up there (App Groups: the group is ticked), then run this again." >&2
  else
    echo "${GITHUB_ACTIONS:+::error::}The build failed and nothing was uploaded, see archive.log and export.log in $D" >&2
  fi
}
# shellcheck disable=SC2086
$HEAVY sh -c "$BUILD" || { explain; exit 1; }
tail -3 "$D/export.log"
uv run --quiet --with-requirements "$HERE/testflight-requirements.txt" python "$HERE/testflight_asc.py" "$BN" "$WTT"
echo "done: build $BN, work dir $D, worktree $WT"
