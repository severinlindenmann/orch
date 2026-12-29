#!/bin/sh
# orch relay onboarding (macOS/Linux): installs orch if it is missing, then connects this folder to the relay.
# Usage: curl -fsSL __RELAY_URL__/onboarding.sh | sh -s -- --workspace ws_xxxxxxxxxx
# It asks for the workspace token (typing stays hidden). Without a terminal it reads ORCH_RELAY_TOKEN.
# The token is never put on a command line (ORCH-2748: shell history, the process list); it goes to orch on
# standard input. --token still works for old texts.
set -eu
RELAY_URL="__RELAY_URL__"
WORKSPACE=""
TOKEN="${ORCH_RELAY_TOKEN:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --workspace) WORKSPACE="$2"; shift 2 ;;
    --token) TOKEN="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
if [ -z "$WORKSPACE" ]; then
  echo "Need --workspace (from the relay admin)." >&2
  exit 2
fi
if [ -z "$TOKEN" ] && ( : </dev/tty ) 2>/dev/null; then  # ( ): in dash a failed ":" ends the script
  printf 'Workspace token from your admin (typing stays hidden): ' >/dev/tty
  trap 'stty echo </dev/tty 2>/dev/null; exit 130' INT TERM
  stty -echo </dev/tty 2>/dev/null || true
  IFS= read -r TOKEN </dev/tty || TOKEN=""
  stty echo </dev/tty 2>/dev/null || true
  trap - INT TERM
  printf '\n' >/dev/tty
fi
if [ -z "$TOKEN" ]; then
  echo "No token given. Run it in a terminal and paste the token when asked (typing stays hidden)." >&2
  exit 2
fi
if ! command -v orch >/dev/null 2>&1; then
  echo "orch is not installed yet. Installing it..."
  curl -fsSL https://raw.githubusercontent.com/severinlindenmann/orch/__INSTALL_REF__/install.sh | ORCH_REF=__INSTALL_REF__ sh
  PATH="$HOME/.local/bin:$PATH"
  export PATH
fi
orch addon add relay --yes
printf '%s\n' "$TOKEN" | orch relay connect "$RELAY_URL" --workspace "$WORKSPACE"
