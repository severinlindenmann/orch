#!/bin/sh
# orch fleet store recipe: Proton Pass (pass-cli). Copy to /usr/local/bin/orch-store-proton-pass (root, 0755).
#   get <name>   prints the value; exit 3 when the item is missing
#   put <name>   the value comes on stdin
# Vault: ORCH_STORE_VAULT (default orch). pass-cli signs in by itself or with the sign-in values of the bootstrap
# file. pass-cli takes a new password only on its command line, which every user of the server could read in
# /proc: put refuses unless /proc hides other users' processes (mount option hidepid=2 or invisible).
set -eu
vault="${ORCH_STORE_VAULT:-orch}"
cmd="${1:-}"; name="${2:-}"
[ -n "$name" ] || { echo "usage: $0 get|put <name>" >&2; exit 2; }
# a failed list is a failure (exit 1), never "missing": a locked vault must not look empty
list=$(pass-cli item list --vault-name "$vault" --output json) || exit 1
# any "title" field equal to the name, wherever pass-cli puts it in its answer
found=$(printf '%s' "$list" | python3 -I -c '
import json, sys
def walk(x):
    if isinstance(x, dict):
        return x.get("title") == sys.argv[1] or any(walk(v) for v in x.values())
    return isinstance(x, list) and any(walk(v) for v in x)
print("yes" if walk(json.load(sys.stdin)) else "no")' "$name") || exit 1
if [ "$found" = no ] && [ "$cmd" = get ]; then exit 3; fi
case "$cmd" in
get) exec pass-cli item view --vault-name "$vault" --item-title "$name" --field password ;;
put)
    grep -qE '^proc /proc .*hidepid=(2|invisible)' /proc/mounts || {
        echo "Refused: mount /proc with hidepid=2 first (pass-cli takes the value on its command line)." >&2; exit 2; }
    value=$(cat)
    if [ "$found" = yes ]; then
        exec pass-cli item update --vault-name "$vault" --item-title "$name" --field "password=$value"
    fi
    exec pass-cli item create login --vault-name "$vault" --title "$name" --username orch-fleet --password "$value" ;;
*) echo "usage: $0 get|put <name>" >&2; exit 2 ;;
esac
