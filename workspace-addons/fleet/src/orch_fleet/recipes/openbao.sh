#!/bin/sh
# orch fleet store recipe: OpenBao (bao; works the same with HashiCorp's vault binary as BAO=vault).
# Copy to /usr/local/bin/orch-store-openbao (root, 0755).
#   get <name>   prints the value; exit 3 when the item is missing
#   put <name>   the value comes on stdin (never on a command line)
# Needs BAO_ADDR and a token (BAO_TOKEN, or the bootstrap file). Items live under ORCH_STORE_PATH (default
# secret/orch) in a kv engine, field value.
set -eu
bao="${BAO:-bao}"
base="${ORCH_STORE_PATH:-secret/orch}"
cmd="${1:-}"; name="${2:-}"
[ -n "$name" ] || { echo "usage: $0 get|put <name>" >&2; exit 2; }
case "$cmd" in
get)
    if out=$("$bao" kv get -field=value "$base/$name" 2>/dev/null); then printf '%s\n' "$out"; exit 0; fi
    # exit 2 from kv get with a working connection means no such item
    "$bao" kv list "$base" >/dev/null 2>&1 || { "$bao" token lookup >/dev/null 2>&1 && exit 3; exit 1; }
    exit 3 ;;
put) exec "$bao" kv put "$base/$name" value=- ;;
*) echo "usage: $0 get|put <name>" >&2; exit 2 ;;
esac
