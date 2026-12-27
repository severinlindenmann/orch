#!/bin/sh
# Connects this project to orch-publish. Installs orch first if it is missing.
# Usage: curl -fsSL __PUBLISH_URL__/onboarding.sh | sh -s -- --workspace ws_xxx
# It asks for the workspace token (typing stays hidden). Without a terminal it reads ORCH_PUBLISH_TOKEN.
# The token is never put on a command line (shell history, the process list); it goes to orch on standard input.
# --token still works for old texts.
set -eu
URL="__PUBLISH_URL__"
INSTALL_URL="__INSTALL_URL__"
WS=""
TOKEN="${ORCH_PUBLISH_TOKEN:-}"
while [ $# -gt 0 ]; do
  case "$1" in
    --workspace) WS="$2"; shift 2 ;;
    --token) TOKEN="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
if [ -z "$WS" ]; then
  echo "Need --workspace (from the publish admin)." >&2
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
  echo "Installing orch ..."
  curl -fsSL "$INSTALL_URL" | ORCH_REF="__INSTALL_REF__" sh
  PATH="$HOME/.local/bin:$PATH"
  export PATH
fi
orch addon add publish --yes
printf '%s\n' "$TOKEN" | orch publish connect "$URL" --workspace "$WS"
