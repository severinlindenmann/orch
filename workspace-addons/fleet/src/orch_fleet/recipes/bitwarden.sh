#!/bin/sh
# orch fleet store recipe: Bitwarden or Vaultwarden (bw). Copy to /usr/local/bin/orch-store-bitwarden (root, 0755).
#   get <name>   prints the value; exit 3 when the item is missing
#   put <name>   the value comes on stdin; a new secure note item (the value never on a command line)
# Needs BW_SESSION (an unlocked session, for example from the bootstrap file) and jq.
set -eu
cmd="${1:-}"; name="${2:-}"
[ -n "$name" ] || { echo "usage: $0 get|put <name>" >&2; exit 2; }
items=$(bw list items --search "$name") || exit 1
id=$(printf '%s' "$items" | jq -r --arg n "$name" '[.[] | select(.name == $n)][0].id // empty')
case "$cmd" in
get)
    [ -n "$id" ] || exit 3
    exec bw get notes "$id" ;;
put)
    value=$(cat)
    if [ -n "$id" ]; then
        bw get item "$id" | ORCH_V="$value" jq '.notes = env.ORCH_V' | bw encode | bw edit item "$id" >/dev/null
    else
        bw get template item | ORCH_V="$value" jq --arg n "$name" \
            '.type = 2 | .secureNote = {"type": 0} | .name = $n | .notes = env.ORCH_V | .login = null' \
            | bw encode | bw create item >/dev/null
    fi ;;
*) echo "usage: $0 get|put <name>" >&2; exit 2 ;;
esac
