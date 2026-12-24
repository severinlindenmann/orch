#!/bin/bash
# the given phases one after the other; every process started meanwhile is counted beside work and idle (spawns.py)
. "$BT/env.sh"
cd "$BT/tree" || exit 4
for ph in "$@"; do
  name=${ph%%:*}; arg=${ph#*:}; [ "$arg" = "$ph" ] && arg=""
  echo "=== $(date +%T) $name $arg  load $(cut -d' ' -f1-3 /proc/loadavg)"
  if [ "$name" = work ]; then (sleep 75; python3 e2e/perf/f6/spawns.py $((arg-150)) spawns-work > "$BT/out/spawns-work.txt" 2>&1) & fi
  if [ "$name" = idle ]; then (sleep 40; python3 e2e/perf/f6/spawns.py $((arg-60)) spawns-idle > "$BT/out/spawns-idle.txt" 2>&1) & fi
  if [ "$name" = bench ]; then for b in automation prs factory needs; do "$ORCH_PY" e2e/perf/f6/passbench.py $b 2>&1 | tail -8 | tee -a "$BT/out/bench.txt"; done; continue; fi
  node e2e/perf/f6/measure.cjs "$name" $arg
  echo "=== $(date +%T) $name ended rc=$?"
  wait
done
echo "ALL DONE $(date +%T)"
