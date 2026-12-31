#!/usr/bin/env bash
# Network reach end to end with real parts (test_e2e.py): builds the relay, installs orch beside the add-on and runs
# the owner's conditions. Linux with bubblewrap and a systemd user session. Used by real-parts.yml and by hand.
set -euo pipefail
addon=$(cd "$(dirname "$0")/.." && pwd)
repo=$(cd "$addon/../.." && pwd)
cargo build --manifest-path "$repo/relay/Cargo.toml" --bin orch-relay
target=$(cargo metadata --manifest-path "$repo/relay/Cargo.toml" --format-version 1 --no-deps |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["target_directory"])')
cd "$addon"
uv sync -q
uv pip install -q -e "$repo/workspace"
# orch takes a test home only under the real home folder, not under /tmp; pytest empties this folder itself
mkdir -p "$HOME/.orch-test"
ORCH_REACH_RELAY="$target/debug/orch-relay" ORCH_REACH_MUST=1 \
  uv run --no-sync pytest -q --basetemp "$HOME/.orch-test/reach-e2e" tests/test_e2e.py "$@"
