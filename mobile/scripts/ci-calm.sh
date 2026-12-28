#!/usr/bin/env bash
# Waits until the simulator's first start is over (mobile.yml, ORCH-2572): the load of the last minute is low, or clearly
# under the last five minutes' (it is falling). At most 8 minutes, then the tests run anyway.
#
#   ci-calm.sh <when the simulator was started, in seconds since 1970>
set -euo pipefail
# the load only rises in the first minutes of a simulator: a low number then means "not yet" (ORCH-4972)
while [ $(($(date +%s) - $1)) -lt 180 ]; do sleep 5; done
for n in $(seq 0 48); do
  read -r _ L1 L5 _ <<< "$(sysctl -n vm.loadavg)"
  if awk -v a="$L1" -v b="$L5" 'BEGIN { exit !(a < 50 || a < 0.6 * b) }'; then break; fi
  sleep 10
done
echo "simulator calm $(($(date +%s) - $1)) s after its start, $((n * 10)) s of them waiting for the load (load $L1, five minutes $L5)"
