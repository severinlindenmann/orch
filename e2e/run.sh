#!/bin/sh
# orch e2e: e2e/run.sh <id|all|rest|long> [--mode local|live] [--fast]
# rest and long are the two parts of all (e2e/parts.py): CI runs them as two jobs so each fits the job time limit.
# Everything runs in a temp folder under a clean environment (env -i): no ORCH_*/XDG_* from the dev shell.
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
case "${1:-}" in agents|AG-*|v2real|V2-R3*|V2-R4*|V2-R5*|V2-R7*|V2-R8*|V2-R9*) exec sh "$HERE/agents/run.sh" "$@" ;; esac  # scenarios with real agents
REPO=$(cd "$HERE/.." && pwd)
WHAT=${1:-all}; [ $# -gt 0 ] && shift
MODE=local; EXTRA=""
while [ $# -gt 0 ]; do
  case "$1" in
    --mode) MODE=$2; shift 2 ;;
    --fast) EXTRA="$EXTRA --fast"; shift ;;
    *) echo "unknown option $1"; exit 2 ;;
  esac
done
# The relay and publish servers are built when any scenario of the run needs them (main.py starts them for P R M F,
# V3-*, LOOK-* and lib.V2_NEEDS_SERVERS). Every id of a comma list is looked at, wherever it stands: "A0,A22" and
# "W0,M1" used to get no build, and main.py then stopped with KeyError 'publish' (ORCH-3147).
NEED_BUILD=no
if [ "$MODE" = local ]; then
  case "$WHAT" in all|rest|long) NEED_BUILD=yes ;; esac
  OLD_IFS=$IFS; IFS=,
  for ID in $WHAT; do
    case "$ID" in
      A|A22|A23|P*|R*|M*|F*|LOOK*|V2|V3|V3-*|V2-P6*|V2-W2*|V2-M1*) NEED_BUILD=yes ;;
    esac
  done
  IFS=$OLD_IFS
fi
if [ -n "${E2E_BUILD_ONLY_PRINT:-}" ]; then echo "build=$NEED_BUILD"; exit 0; fi  # for the test: says the choice, builds and runs nothing
REAL_HOME=$HOME
# A TEST network (#815): orch only lets the scripted test human act in workspaces under <account home>/.orch-test, with
# its own tool folder (ORCH_HOME) there too. Both live under that folder; no .git/.orch/.agents above it. orch takes the
# account home from the account database, never $HOME: on the orch edge runner HOME is a job folder inside it
# (ORCH-1542), so the test folder is found the same way here (~user asks the account database).
ACCT_HOME=$(eval "echo ~$(id -un)")
case "$ACCT_HOME" in /*) ;; *) ACCT_HOME=$REAL_HOME ;; esac
mkdir -p "$ACCT_HOME/.orch-test"
chmod 700 "$ACCT_HOME/.orch-test"
TMP=$(mktemp -d "$ACCT_HOME/.orch-test/e2e-XXXX")
OHOME=$(mktemp -d "$ACCT_HOME/.orch-test/e2e-home-XXXX")
. "$HERE/cleanup.sh"  # ends what the run left alive, removes both folders, keeps the run's exit code (ORCH-2397)
trap e2e_cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir -p "$TMP/home"

BINS='{}'
if [ "$NEED_BUILD" = yes ]; then
  export PATH="/opt/homebrew/opt/rustup/bin:$PATH"
  ( cd "$REPO/publish" && cargo build --release -j 4 -q )
  ( cd "$REPO/relay" && cargo build --release -j 4 -q )
  PT=${CARGO_TARGET_DIR:-$REPO/publish/target}; RT=${CARGO_TARGET_DIR:-$REPO/relay/target}  # a shared build folder is respected
  BINS="{\"publish\": \"$PT/release/orch-publish\", \"relay\": \"$RT/release/orch-relay\"}"
fi

# live: admin tokens from Proton Pass (never printed): "orch publish admin token", "orch relay admin token"
if [ "$MODE" = live ] && [ -z "${E2E_PUBLISH_ADMIN_TOKEN:-}" ] && [ -x "$REAL_HOME/orch-dev/scripts/pass-login.sh" ]; then
  . /dev/stdin <<PASS || true
$("$REAL_HOME/orch-dev/scripts/pass-login.sh" 2>/dev/null)
PASS
  LIST=$(pass-cli item list --vault-name Agents 2>/dev/null || true)
  for T in "publish:E2E_PUBLISH_ADMIN_TOKEN" "relay:E2E_RELAY_ADMIN_TOKEN"; do
    ID=$(printf '%s\n' "$LIST" | grep "orch ${T%%:*} admin token (state=Active)" | sed 's/^- \[\(.*\)\]:.*/\1/' | head -1)
    [ -n "$ID" ] && export "${T##*:}=$(pass-cli item view --vault-name Agents --item-id "$ID" --field password 2>/dev/null || true)"
  done
fi

# Python 3.11 or newer for the driver (--python below): GitHub's macOS machines have only the system's 3.9 on this
# short PATH, and uv fetches one when none is there (ORCH-2530, the phone walk's harness runs there).
# minimal PATH: uv, node, git, claude, codex live in these folders
EXTRA_PATH=""
for c in uv node git claude codex python3 tmux; do
  p=$(command -v "$c" 2>/dev/null || true)
  [ -n "$p" ] && EXTRA_PATH="$EXTRA_PATH:$(dirname "$p")"
done
EXTRA_PATH=${EXTRA_PATH#:}

env -i HOME="$TMP/home" PATH="$(dirname "$(command -v uv)"):/usr/bin:/bin" USER=e2e LANG=en_US.UTF-8 TERM=dumb ORCH_HOME_STRICT=1 \
  E2E_PUBLISH_ADMIN_TOKEN="${E2E_PUBLISH_ADMIN_TOKEN:-}" E2E_RELAY_ADMIN_TOKEN="${E2E_RELAY_ADMIN_TOKEN:-}" \
  E2E_SHARE_MB="${E2E_SHARE_MB:-20}" E2E_SHARE_FILE="${E2E_SHARE_FILE:-}" CI="${CI:-}" E2E_SHOTS="${E2E_SHOTS:-}" PW_DIR="${PW_DIR:-}" E2E_PATH_EXTRA="$EXTRA_PATH" E2E_ORCH_HOME="$OHOME" E2E_REAL_HOME="$REAL_HOME" UV_CACHE_DIR="${UV_CACHE_DIR:-$REAL_HOME/.cache/uv}" \
  uv run --no-project --quiet --python '>=3.11' --with cryptography --with jsonschema python "$HERE/main.py" "$WHAT" --mode "$MODE" \
  --tmp "$TMP" --repo "$REPO" --bins "$BINS" $EXTRA
