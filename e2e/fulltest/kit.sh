#!/bin/sh
# The full test kit: one command for everything. How a test agent uses it: README.md in this folder.
#   e2e/fulltest/kit.sh areas | start <area> | list | orch <env> <workspace> <words> | walk <env> ... | draft | join | stop <env>
set -eu
HERE=$(cd "$(dirname "$0")" && pwd)
exec uv run --no-project --quiet --python '>=3.11' python "$HERE/kit.py" "$@"
