#!/usr/bin/env bash
# One Windows run in a fresh winvm clone (ORCH-1127): make a clone of golden, set it up, run the workspace tests,
# the CLI smoke with the junction check and the standard-user install, pull the results, and remove the clone - also when a step fails or the run is stopped.
#   e2e/winvm/run.sh <commit> [out-dir]          env: WINVM_CLONE (o1127), WINVM_CPUS (4), WINVM_MEM (8G), WINVM_PART (1/1)
#   WINVM_REPO: the git clone that holds <commit> (default: the one this script is in).
# The host allows one clone from this Mac: every run takes the shared slot first (slot.py, ORCH-4173) and waits in
# its line; WINVM_KIND says its place (release, manual = default, develop), WINVM_WHO names it in winvm ls.
# WINVM_NO_WAIT=1: exit 75 when the slot is busy.
set -euo pipefail
COMMIT="${1:?commit}"; OUT="${2:-$PWD/winvm-out}"
NAME="${WINVM_CLONE:-o1127}"; CPUS="${WINVM_CPUS:-4}"; MEM="${WINVM_MEM:-8G}"; PART="${WINVM_PART:-1/1}"
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="${WINVM_REPO:-$(git -C "$HERE" rev-parse --show-toplevel)}"
export PATH="$HOME/.local/bin:$PATH"
mkdir -p "$OUT"

# The slot: held by this shell ($$), so it is free again when the run ends in any way.
slot=(python3 "$HERE/slot.py")
nowait=(); [ "${WINVM_NO_WAIT:-}" = 1 ] && nowait=(--no-wait)
# The dispatcher's runs wait at most WINVM_SLOT_WAIT seconds (default 2 h, then the commit counts as failed), so a
# clone someone forgot to remove never holds it forever; a run by hand waits for its turn.
[ "${WINVM_KIND:-manual}" = manual ] || nowait+=(--max "${WINVM_SLOT_WAIT:-7200}")
if ! "${slot[@]}" take --who "${WINVM_WHO:-run of ${COMMIT:0:10} ($(id -un))}" --kind "${WINVM_KIND:-manual}" \
    --hold-pid $$ --clone "$NAME" ${nowait[@]+"${nowait[@]}"}; then
  echo "the Windows VM slot is busy"; exit 75
fi
export WINVM_SLOT_HELD="$NAME"  # the winvm client then takes no second turn for our own create

cleanup() {
  rc=$?
  winvm stop "$NAME" >/dev/null 2>&1 || winvm stop "$NAME" --force >/dev/null 2>&1 || true
  if winvm rm "$NAME" >/dev/null 2>&1 || ! winvm ls 2>/dev/null | grep -q "^$NAME "; then echo "clone $NAME removed"
    "${slot[@]}" release --hold-pid $$ || true
  else echo "WARNING: clone $NAME could not be removed: it keeps the Windows VM slot until it is gone"; rc=1
    "${slot[@]}" hand-to-clone --hold-pid $$ --clone "$NAME" || true; fi
  exit $rc
}
trap cleanup EXIT
trap 'exit 130' INT TERM

t0=$SECONDS
stamp() { echo "STEP $1 $((SECONDS - $2))s" | tee -a "$OUT/timings.txt"; }
: > "$OUT/timings.txt"

# A clone left behind by a crashed run of this lane is removed first (it is ours: same name).
winvm ls | grep -q "^$NAME " && { winvm stop "$NAME" >/dev/null 2>&1 || true; winvm rm "$NAME"; }
# The host allows one remotely created clone: when another one holds the slot (a helper's own clone), wait for it
# instead of failing the commit in 0 min (ORCH-4097); WINVM_SLOT_WAIT seconds (default 2 h), then it counts as failed.
t=$SECONDS
while ! made="$(winvm create "$NAME" "$CPUS" "$MEM" 2>&1)"; do
  echo "$made"
  case "$made" in *"limit of"*"reached"*) ;; *) exit 1 ;; esac
  [ $((SECONDS - t)) -lt "${WINVM_SLOT_WAIT:-7200}" ] || { echo "no free Windows VM slot after ${WINVM_SLOT_WAIT:-7200}s"; exit 1; }
  echo "the Windows VM slot is taken by another clone: waiting"
  sleep "${WINVM_SLOT_PAUSE:-60}"
done
echo "$made"; winvm start "$NAME"; stamp clone-up $t

t=$SECONDS
git -C "$REPO" archive --format=zip -o "$OUT/src.zip" "$COMMIT"
# The golden image reads the VM's hardware clock (UTC) as local time (W. Europe) and its time service is stopped,
# so a clone runs 1 h behind and https to PyPI fails ("not valid yet") when its key changed in that hour
# (ORCH-4198). Set the clone's clock from this Mac's before anything downloads.
# With the right clock every clone downloads and installs Windows updates during the tests (3x slower, ORCH-4421):
# turn Windows Update off first. Best effort: a refused step only makes the run slower.
winvm run "$NAME" "$HERE/no-updates.ps1" || echo "no-updates.ps1 failed: Windows Update may run during the tests"
winvm ssh "$NAME" "Set-Date -Date ([DateTime]::new(1970,1,1,0,0,0,[DateTimeKind]::Utc).AddSeconds($(date -u +%s)).ToLocalTime()) | Out-Null"
winvm ssh "$NAME" 'New-Item -ItemType Directory -Force C:\ci | Out-Null'
winvm push "$NAME" "$OUT/src.zip" C:/ci/src.zip
winvm run "$NAME" "$HERE/setup.ps1" | tee "$OUT/setup.log"
stamp setup $t

t=$SECONDS; set +e
# winvm passes arguments as quoted strings ('-Part' never binds as a name): positional arguments only.
job="$(winvm run "$NAME" --detach "$HERE/tests.ps1" "$PART" "$CPUS" | sed -n 's/.*job \([0-9A-Za-z_-]*\) started.*/\1/p' | tail -1)"
[ -n "$job" ] || { echo "no job id from winvm run --detach"; exit 1; }
# A hung job must not hold the only clone: the tests get WINVM_TEST_MAX seconds (default 3 h), then count as failed.
max="${WINVM_TEST_MAX:-10800}"
# Exit 255 = ssh could not reach the clone (a busy guest misses the banner exchange): the job still runs there, so
# wait again instead of counting the tests as failed and starting the smoke beside them (ORCH-1653).
drops=0; maxdrops="${WINVM_SSH_DROPS:-10}"
while :; do
  winvm wait "$NAME" "$job" 540 > "$OUT/tests.log.part" 2>&1; trc=$?
  if [ $trc -eq 255 ] && [ $drops -lt "$maxdrops" ]; then
    drops=$((drops + 1)); echo "connection to $NAME dropped while waiting (drop $drops of $maxdrops): waiting again"
    sleep "${WINVM_DROP_PAUSE:-30}"; continue
  fi
  mv "$OUT/tests.log.part" "$OUT/tests.log"
  [ $trc -eq 124 ] || break
  [ $((SECONDS - t)) -lt "$max" ] || { echo "tests still running after ${max}s: stopped" >> "$OUT/tests.log"; trc=124; break; }
done
[ $drops -eq 0 ] || echo "connection drops while waiting for the tests: $drops" >> "$OUT/tests.log"
set -e; stamp tests $t
winvm pull "$NAME" C:/ci/junit.xml "$OUT/junit.xml" || true

t=$SECONDS; set +e
winvm run "$NAME" "$HERE/smoke.ps1" > "$OUT/smoke.log" 2>&1; src=$?
set -e; stamp smoke $t

t=$SECONDS; set +e
winvm run "$NAME" "$HERE/standard-user.ps1" "$COMMIT" > "$OUT/standard-user.log" 2>&1; urc=$?
set -e; stamp standard-user $t
stamp total $t0
echo "tests rc=$trc smoke rc=$src standard-user rc=$urc" | tee -a "$OUT/timings.txt"
[ $trc -eq 0 ] && [ $src -eq 0 ] && [ $urc -eq 0 ]
