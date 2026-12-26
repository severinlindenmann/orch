#!/bin/sh
# orch fleet store recipe: gopass (pass-compatible, GPG or age). Copy to /usr/local/bin/orch-store-gopass (root, 0755).
#   get <name>   prints the value; exit 3 when the item is missing
#   put <name>   the value comes on stdin
# Items live under ORCH_STORE_PREFIX (default orch/).
set -eu
prefix="${ORCH_STORE_PREFIX:-orch/}"
cmd="${1:-}"; name="${2:-}"
[ -n "$name" ] || { echo "usage: $0 get|put <name>" >&2; exit 2; }
case "$cmd" in
get)
    gopass list --flat >/dev/null || exit 1
    gopass list --flat | grep -qxF "$prefix$name" || exit 3
    exec gopass show --password "$prefix$name" ;;
put) exec gopass insert --force "$prefix$name" ;;
*) echo "usage: $0 get|put <name>" >&2; exit 2 ;;
esac
