#!/bin/sh
# Holds one test environment of the full test (started by kit.py start, never by hand): keeper.sh <env folder> <words
# for keeper.py>. It ends at its time limit, at `kit.sh stop`, or when its start failed; then cleanup.sh ends every
# process of the environment and removes its two folders, whatever happened before.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
DIR=$1; shift
TMP="$DIR/run"; OHOME="$DIR/orch"
case "$DIR" in */.orch-test/*) ;; *) echo "keeper: $DIR is not under .orch-test"; exit 2 ;; esac
. "$HERE/../cleanup.sh"
trap e2e_cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -p "$TMP/home" "$OHOME"
REAL_HOME=$HOME
# Only these programs of the computer are on the environment's PATH: no real agent tool and no real gh, so nothing in a
# test environment can start a model, spend money or reach GitHub. keeper.py puts stand-ins under those names.
mkdir -p "$TMP/tools" "$TMP/stand-ins"
for c in uv node git python3 tmux; do
  p=$(command -v "$c" 2>/dev/null || true)
  [ -n "$p" ] && ln -s "$p" "$TMP/tools/$c"
done
env -i HOME="$TMP/home" PATH="$TMP/tools:/usr/bin:/bin" USER=e2e LANG=en_US.UTF-8 TERM=dumb ORCH_HOME_STRICT=1 \
  E2E_PATH_EXTRA="$TMP/stand-ins:$TMP/tools" E2E_ORCH_HOME="$OHOME" E2E_REAL_HOME="$REAL_HOME" \
  UV_CACHE_DIR="${UV_CACHE_DIR:-$REAL_HOME/.cache/uv}" \
  uv run --no-project --quiet --python '>=3.11' --with cryptography --with jsonschema python "$HERE/keeper.py" --dir "$DIR" "$@"
