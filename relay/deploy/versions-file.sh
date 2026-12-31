#!/bin/sh
# Print the versions file (<service>-latest.json) that orch-server-update reads: the newest version, its commit
# and the SHA-256 of each Linux program, of the service file and of the update command itself (the update says when a
# server has others; ORCH-5187). One "name": "value" per line; the reader takes nothing else.
set -eu
[ "$#" -eq 4 ] || { echo 'Usage: versions-file.sh <relay|publish> <VERSION> <commit> <folder with the .sha256 files>' >&2; exit 1; }
SVC=$1; VERSION=$2; COMMIT=$3; DIR=$4
case "$SVC" in relay|publish) ;; *) echo 'Choose relay or publish.' >&2; exit 1 ;; esac
printf '%s\n' "$VERSION" | LC_ALL=C grep -Eq '^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}$' || { echo 'Use a version like 0.2.0.' >&2; exit 1; }
printf '%s\n' "$COMMIT" | LC_ALL=C grep -Eq '^[0-9a-f]{8}$' || { echo 'Use the 8-character commit the programs report.' >&2; exit 1; }
sum() {
    s=$(cut -d ' ' -f 1 "$DIR/orch-$SVC-linux-$1.sha256")
    printf '%s\n' "$s" | LC_ALL=C grep -Eq '^[0-9a-f]{64}$' || { echo "No SHA-256 for $1." >&2; exit 1; }
    printf '%s' "$s"
}
X86=$(sum x86_64)
ARM=$(sum aarch64)
DEPLOY=$(dirname "$0")/../../$SVC/deploy
command -v sha256sum >/dev/null 2>&1 || sha256sum() { shasum -a 256 "$@"; }  # macOS, for the tests
for f in "orch-$SVC.service" orch-server-update; do
    [ -f "$DEPLOY/$f" ] || { echo "No $f in $SVC/deploy." >&2; exit 1; }
done
UNIT=$(sha256sum "$DEPLOY/orch-$SVC.service" | cut -d ' ' -f 1)
UPDATE=$(sha256sum "$DEPLOY/orch-server-update" | cut -d ' ' -f 1)
printf '{\n  "service": "%s",\n  "version": "%s",\n  "commit": "%s",\n  "sha256_x86_64": "%s",\n  "sha256_aarch64": "%s",\n  "sha256_service_file": "%s",\n  "sha256_update_command": "%s"\n}\n' \
    "$SVC" "$VERSION" "$COMMIT" "$X86" "$ARM" "$UNIT" "$UPDATE"
