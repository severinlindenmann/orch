#!/usr/bin/env bash
# One Windows run in a fresh winvm clone (ORCH-1127): make a clone of golden, set it up, run the workspace tests,
# the CLI smoke with the junction check and the standard-user install, pull the results, and remove the clone - also when a step fails or the run is stopped.
#   e2e/winvm/run.sh <commit> [out-dir]          env: WINVM_CLONE (o1127), WINVM_CPUS (4), WINVM_MEM (8G), WINVM_PART (1/1)
#   WINVM_REPO: the git clone that holds <commit> (default: the one this script is in).
# The host allows one clone from this Mac: every run takes the shared slot first (slot.py, ORCH-4173) and waits in
# its line; WINVM_KIND says its place (release, manual = default, develop), WINVM_WHO names it in winvm ls.
# WINVM_NO_WAIT=1: exit 75 when the slot is busy.
# The host guard (vm-guard on BATTLEBOX, Management MGMT-148) refuses a start that would book more than 40 of 48 GB
# or 36 vCPUs, runs test clones at background priority on a busy host, and pauses (15 % free memory) or stops (5 %)
# them. None of that says anything about the tested commit: run.sh waits WINVM_HOST_WAIT seconds (default 30 min)
# for room, after it tried a small clone (2 CPU, 4G) instead; a start the guard still refuses ends in exit 76, a clone found paused or stopped after a failed step in
# exit 77, both "host full, try later" (ORCH-4373). 77 is read from winvm ls, which a shutdown inside Windows could
# also cause: the dispatcher counts it, and the same commit host-full too often counts as failed.
# At background priority the suite runs 3-4 times slower (faf5d2f7, 18 Dec: 77-91 % after 3 h): tests still moving at
# WINVM_TEST_MAX end in exit 78 "host busy, try later", counted like 77 (a commit that makes the suite slow goes red
# after a few). Tests that stopped moving are stopped in the clone before the smoke and count as failed (ORCH-4532).
# Getting the clone ready has limits of its own (ORCH-6848: a setup that hung held the only slot without end): every
# create, start or remove gets WINVM_CLONE_MAX seconds (default 30 min), copy and setup together WINVM_SETUP_MAX
# (default 3 h; slowest good one seen: 74 min). Past a limit: exit 78 too, and the clone is removed.
# The same for what follows (ORCH-6899): stopping stuck tests and the pull get WINVM_CLONE_MAX, the smoke
# WINVM_SMOKE_MAX (default 1 h; slowest seen: 2 min), the standard-user install WINVM_STANDARD_USER_MAX (default
# 2 h; slowest seen: 13 min). A `winvm wait` that does not come back after WINVM_WAIT_CALL_MAX seconds (default 15
# min; it asks for 9) is tried again like a dropped connection, then exit 78.
set -euo pipefail
COMMIT="${1:?commit}"; OUT="${2:-$PWD/winvm-out}"
NAME="${WINVM_CLONE:-o1127}"; CPUS="${WINVM_CPUS:-4}"; MEM="${WINVM_MEM:-8G}"; PART="${WINVM_PART:-1/1}"
SMALL_CPUS=2; SMALL_MEM=4G  # used when the host guard refuses to start the full size
HERE="$(cd "$(dirname "$0")" && pwd)"; REPO="${WINVM_REPO:-$(git -C "$HERE" rev-parse --show-toplevel)}"
export PATH="$HOME/.local/bin:$PATH"
mkdir -p "$OUT"

# The slot: held by this shell ($$), so it is free again when the run ends in any way.
slot=(python3 "$HERE/slot.py")
nowait=(); [ "${WINVM_NO_WAIT:-}" = 1 ] && nowait=(--no-wait)
# The dispatcher's runs wait at most WINVM_SLOT_WAIT seconds (default 2 h), so a clone someone forgot to remove never
# holds its loop forever: exit 75, "try later", never a failed commit (ORCH-6493). A run by hand waits for its turn.
[ "${WINVM_KIND:-manual}" = manual ] || nowait+=(--max "${WINVM_SLOT_WAIT:-7200}")
if ! "${slot[@]}" take --who "${WINVM_WHO:-run of ${COMMIT:0:10} ($(id -un))}" --kind "${WINVM_KIND:-manual}" \
    --hold-pid $$ --clone "$NAME" ${nowait[@]+"${nowait[@]}"}; then
  echo "the Windows VM slot is busy"; exit 75
fi
export WINVM_SLOT_HELD="$NAME"  # the winvm client then takes no second turn for our own create

CLONE_MAX="${WINVM_CLONE_MAX:-1800}"; SETUP_MAX="${WINVM_SETUP_MAX:-10800}"; WAIT_MAX="${WINVM_WAIT_CALL_MAX:-900}"
LATE="$OUT/step-timed-out"; rm -f "$LATE"
limited() { local s="$1"; shift; python3 "$HERE/limit.py" "$s" "$LATE" "$@"; }
# winvm ls has its own short limit and marker: a host that does not answer it must not hold the run either.
LS_LATE="$OUT/ls-timed-out"; rm -f "$LS_LATE"
ls_vms() { WINVM_SLOT_SKIP=1 python3 "$HERE/limit.py" "${WINVM_LS_MAX:-60}" "$LS_LATE" winvm ls 2>/dev/null; }

cleanup() {
  rc=$?
  limited "$CLONE_MAX" winvm stop "$NAME" >/dev/null 2>&1 \
    || limited "$CLONE_MAX" winvm stop "$NAME" --force >/dev/null 2>&1 || true
  # Gone only when ls answered and does not name it: no answer is no proof.
  if limited "$CLONE_MAX" winvm rm "$NAME" >/dev/null 2>&1 \
      || { list="$(ls_vms)" && ! grep -q "^$NAME " <<< "$list"; }; then echo "clone $NAME removed"
    "${slot[@]}" release --hold-pid $$ || true
  else echo "WARNING: clone $NAME could not be removed: it keeps the Windows VM slot until it is gone"
    case $rc in 75|76|77|78) ;; *) rc=1 ;; esac  # "try later" stays "try later"
    "${slot[@]}" hand-to-clone --hold-pid $$ --clone "$NAME" || true; fi
  exit $rc
}
trap cleanup EXIT
trap 'exit 130' INT TERM

HOST_FULL=76; HOST_STOPPED=77; HOST_SLOW=78
# A guard refusal (Management MGMT-150, checked on a real refused start): exit 1 like every winvm error, with
#   vm-guard: no room to start <vm>: <reason>.[ Stop a test VM first: <vm> (<n> GB).]
#   winvm: not started: no room on the host (see above)
# so the words decide, never the exit code (WINVM_GUARD_WORDS overrides them, an extended grep pattern, any case).
guard_said() { printf '%s' "$1" | grep -qiE "${WINVM_GUARD_WORDS:-no room to start|not started: no room on the host}"; }
host_full() { echo "host full, try later: $*" | tee "$OUT/host-full.txt"; exit "${HOST_RC:-$HOST_FULL}"; }
# The clone's state in winvm ls (running, stopped, paused: the guard's pause shows as paused since MGMT-150); empty
# when ls did not answer or the clone is gone.
clone_state() { { ls_vms || true; } | awk -v n="$NAME" '$1 == n { print $2 }'; }
# After a failed step: a clone that is no longer running was paused or stopped by the host guard, not by the tests.
guard_stopped() {
  local s; s="$(clone_state)" || s=""
  case "$s" in ""|running) return 0 ;; esac
  HOST_RC=$HOST_STOPPED host_full "the host guard $([ "$s" = stopped ] && echo stopped || echo paused) the clone $NAME during $1 (state: $s)"
}

# Called after a step: ends the run as "host busy" when that step was ended at its time limit.
in_time() {
  [ -e "$LATE" ] || return 0
  # A clone that is being made, started or removed is rightly not running: that is no guard's work.
  case "$1" in "the clone create"|"the start"|removing*) ;; *) guard_stopped "$1" ;; esac
  HOST_RC=$HOST_SLOW host_full "$1 of $NAME was still running at its time limit"
}

t0=$SECONDS
stamp() { echo "STEP $1 $((SECONDS - $2))s" | tee -a "$OUT/timings.txt"; }
: > "$OUT/timings.txt"

# A clone left behind by a crashed run of this lane is removed first (it is ours: same name).
list="$(ls_vms)" || [ ! -e "$LS_LATE" ] || HOST_RC=$HOST_SLOW host_full "winvm ls did not answer"
grep -q "^$NAME " <<< "$list" && { limited "$CLONE_MAX" winvm stop "$NAME" >/dev/null 2>&1 || true; rm -f "$LATE"
  limited "$CLONE_MAX" winvm rm "$NAME" || { in_time "removing the old clone"; exit 1; }; }
# The host allows one remotely created clone: when another one holds the slot (a helper's own clone), wait for it
# instead of failing the commit in 0 min (ORCH-4097); WINVM_SLOT_WAIT seconds (default 2 h), then exit 75 (try later).
t=$SECONDS; tg=""
while ! made="$(limited "$CLONE_MAX" winvm create "$NAME" "$CPUS" "$MEM" 2>&1)"; do
  echo "$made"
  in_time "the clone create"
  if guard_said "$made"; then
    tg=${tg:-$SECONDS}
    [ $((SECONDS - tg)) -lt "${WINVM_HOST_WAIT:-1800}" ] || host_full "the host guard refused the clone $NAME: $made"
    echo "the host is full (host guard): waiting for room"; sleep "${WINVM_SLOT_PAUSE:-60}"; continue
  fi
  case "$made" in *"limit of"*"reached"*) ;; *) exit 1 ;; esac
  [ $((SECONDS - t)) -lt "${WINVM_SLOT_WAIT:-7200}" ] || { echo "no free Windows VM slot after ${WINVM_SLOT_WAIT:-7200}s"; exit 75; }
  echo "the Windows VM slot is taken by another clone: waiting"
  sleep "${WINVM_SLOT_PAUSE:-60}"
done
echo "$made"
# The host guard refuses a start that would book too much memory or too many vCPUs: wait for room, then try later.
th=$SECONDS
while ! started="$(limited "$CLONE_MAX" winvm start "$NAME" 2>&1)"; do
  echo "$started"
  in_time "the start"
  # A slow boot on a busy host (ORCH-6529: a small clone answered only after 7 to 14 min): the clone runs on, so
  # keep asking it for WINVM_BOOT_WAIT seconds; still silent is the host, not the commit (exit 78, counted).
  case "$started" in *"sshd not reachable"*)
    tb=$SECONDS
    until limited "$CLONE_MAX" winvm ssh "$NAME" exit >/dev/null 2>&1; do
      in_time "the boot check"
      [ $((SECONDS - tb)) -lt "${WINVM_BOOT_WAIT:-1200}" ] || HOST_RC=$HOST_SLOW host_full "$NAME did not finish booting"
      echo "$NAME is still booting: waiting"; sleep "${WINVM_SLOT_PAUSE:-60}"
    done
    break ;;
  esac
  guard_said "$started" || exit 1
  # No room for this size: go on with a small clone rather than test nothing (ORCH-6529, 4 GB free for days).
  if [ "${MEM%G}" -gt "${SMALL_MEM%G}" ]; then
    [ "$CPUS" -le "$SMALL_CPUS" ] || CPUS="$SMALL_CPUS"; MEM="$SMALL_MEM"
    echo "no room for the full size: a smaller clone ($CPUS CPU, $MEM)"
    limited "$CLONE_MAX" winvm rm "$NAME" || { in_time "removing the full-size clone"; exit 1; }
    made="$(limited "$CLONE_MAX" winvm create "$NAME" "$CPUS" "$MEM" 2>&1)" || { echo "$made"
      in_time "the clone create"; guard_said "$made" || exit 1
      host_full "the host guard refused the clone $NAME: $made"; }
    echo "$made"; continue
  fi
  [ $((SECONDS - th)) -lt "${WINVM_HOST_WAIT:-1800}" ] || host_full "the host guard refused to start $NAME: $started"
  echo "the host is full (host guard): waiting for room"; sleep "${WINVM_SLOT_PAUSE:-60}"
done
echo "$started"; stamp clone-up $t
# A small clone is far too slow for everything (ORCH-6529: 11 % in 80 min): it gets a fixed short set (tests.ps1),
# no CLI smoke and no standard-user install, and short-set.txt makes the result say so.
SET=full; max="${WINVM_TEST_MAX:-10800}"; rm -f "$OUT/short-set.txt"
if [ "${MEM%G}" -le "${SMALL_MEM%G}" ]; then
  SET=short; max="${WINVM_TEST_MAX:-3600}"
  echo "SHORT SET only (start, add-on install, processes, paths); not run: the rest of the tests, smoke, standard user" \
    | tee "$OUT/short-set.txt"
fi

# A busy clone misses the ssh banner exchange now and then (ORCH-6529): a step that never reached it is tried again,
# WINVM_SSH_DROPS times; still unreachable is the host, not the commit (exit 78, counted).
reach() {  # reach <log> <winvm command...>
  local log="$1" n=0 rc; shift
  while :; do
    set +e; "$@" 2>&1 | tee "$log"; rc=${PIPESTATUS[0]}; set -e
    [ $rc -ne 0 ] || return 0
    [ $rc -eq 255 ] || grep -qE "winvm: could not prepare|timed out during banner exchange" "$log" || return $rc
    n=$((n + 1))
    [ $n -le "${WINVM_SSH_DROPS:-10}" ] || HOST_RC=$HOST_SLOW host_full "$NAME could not be reached (busy host)"
    echo "connection to $NAME failed (try $n): again"; sleep "${WINVM_DROP_PAUSE:-30}"
  done
}

t=$SECONDS
ready_by=$((SECONDS + SETUP_MAX))
by() { limited "$((ready_by - SECONDS))" "$@"; }  # copy and setup share one limit
get_ready() {  # get_ready <what> <log> <winvm command...>
  local what="$1" log="$2" rc=0; shift 2
  reach "$log" by "$@" || rc=$?
  in_time "$what"
  return $rc
}
git -C "$REPO" archive --format=zip -o "$OUT/src.zip" "$COMMIT"
# git archive stamps the commit into built.txt (export-subst, for GitHub's source zip), so the tests would think they
# run a downloaded release (ORCH-6951): put the file back as committed, as GitHub's own checkout has it.
built=workspace/src/orch/built.txt
if git -C "$REPO" cat-file -e "$COMMIT:$built" 2>/dev/null; then
  mkdir -p "$OUT/plain/${built%/*}"
  git -C "$REPO" show "$COMMIT:$built" > "$OUT/plain/$built"
  zipfile="$(cd "$OUT" && pwd)/src.zip"
  (cd "$OUT/plain" && zip -q "$zipfile" "$built")
fi
# The golden image reads the VM's hardware clock (UTC) as local time (W. Europe) and its time service is stopped,
# so a clone runs 1 h behind and https to PyPI fails ("not valid yet") when its key changed in that hour
# (ORCH-4198). Set the clone's clock from this Mac's before anything downloads.
# With the right clock every clone downloads and installs Windows updates during the tests (3x slower, ORCH-4421):
# turn Windows Update off first. Best effort: a refused step only makes the run slower.
by winvm run "$NAME" "$HERE/no-updates.ps1" || echo "no-updates.ps1 failed: Windows Update may run during the tests"
in_time "turning updates off"
get_ready "setting the clock" "$OUT/clone.log" winvm ssh "$NAME" "Set-Date -Date ([DateTime]::new(1970,1,1,0,0,0,[DateTimeKind]::Utc).AddSeconds($(date -u +%s)).ToLocalTime()) | Out-Null"
get_ready "the copy" "$OUT/clone.log" winvm ssh "$NAME" 'New-Item -ItemType Directory -Force C:\ci | Out-Null'
get_ready "the copy" "$OUT/clone.log" winvm push "$NAME" "$OUT/src.zip" C:/ci/src.zip
prc=0; get_ready setup "$OUT/setup.log" winvm run "$NAME" "$HERE/setup.ps1" || prc=$?
# Never setup's own code: it runs the tested source, and 75-78 mean "try later" to the dispatcher.
[ $prc -eq 0 ] || { guard_stopped setup; echo "setup failed (exit $prc)"; exit 1; }
stamp setup $t

t=$SECONDS; set +e
# winvm passes arguments as quoted strings ('-Part' never binds as a name): positional arguments only.
job="$(limited "$CLONE_MAX" winvm run "$NAME" --detach "$HERE/tests.ps1" "$PART" "$CPUS" "$SET" | sed -n 's/.*job \([0-9A-Za-z_-]*\) started.*/\1/p' | tail -1)"
set -e; in_time "starting the tests"; set +e
[ -n "$job" ] || { echo "no job id from winvm run --detach"; exit 1; }
# A hung job must not hold the only clone: the tests get WINVM_TEST_MAX seconds (default 3 h). Then tests whose log
# still grew in the last wait are slowed by the host (exit 78); tests whose log stood still count as failed.
seen=-1; moved=1
# Exit 255 = ssh could not reach the clone (a busy guest misses the banner exchange): the job still runs there, so
# wait again instead of counting the tests as failed and starting the smoke beside them (ORCH-1653).
drops=0; maxdrops="${WINVM_SSH_DROPS:-10}"
while :; do
  rm -f "$LATE"
  limited "$WAIT_MAX" winvm wait "$NAME" "$job" 540 > "$OUT/tests.log.part" 2>&1; trc=$?
  if [ $trc -ne 0 ]; then
    state="$(clone_state)"
    # Paused by the host guard (15 % free memory): the job goes on once the host has room; wait, it is no drop.
    if [ -n "$state" ] && [ "$state" != running ] && [ "$state" != stopped ] \
        && [ $((SECONDS - t)) -lt "$max" ]; then
      echo "the clone $NAME is $state (host guard): waiting"; sleep "${WINVM_DROP_PAUSE:-30}"; continue
    fi
    [ "$state" != stopped ] || { mv "$OUT/tests.log.part" "$OUT/tests.log"; guard_stopped tests; }
  fi
  # The wait itself hung (its own 124 means "still running"): as good as a dropped connection.
  [ ! -e "$LATE" ] || trc=255
  if [ $trc -eq 255 ] && [ $drops -lt "$maxdrops" ]; then
    drops=$((drops + 1)); echo "connection to $NAME dropped while waiting (drop $drops of $maxdrops): waiting again"
    sleep "${WINVM_DROP_PAUSE:-30}"; continue
  fi
  mv "$OUT/tests.log.part" "$OUT/tests.log"
  in_time "waiting for the tests"
  [ $trc -eq 124 ] || break
  size="$(wc -c < "$OUT/tests.log" | tr -d ' ')"; [ "$size" -gt "$seen" ] && moved=1 || moved=0; seen=$size
  [ $((SECONDS - t)) -lt "$max" ] || { echo "tests still running after ${max}s: stopped" >> "$OUT/tests.log"; trc=124; break; }
done
[ $drops -eq 0 ] || echo "connection drops while waiting for the tests: $drops" >> "$OUT/tests.log"
[ $trc -eq 0 ] || guard_stopped tests
if [ $trc -eq 124 ]; then
  [ $moved -eq 0 ] || HOST_RC=$HOST_SLOW host_full "the tests were still running after ${max}s (a slow host)"
  # Stuck: stop the tests in the clone, or the smoke runs beside them and finds orch in use (faf5d2f7, 18 Dec).
  echo "the tests stopped moving: stopping them in the clone" >> "$OUT/tests.log"
  limited "$CLONE_MAX" winvm ssh "$NAME" 'Get-Process python*, uv, pytest* -ErrorAction SilentlyContinue | Stop-Process -Force' \
    >> "$OUT/tests.log" 2>&1
  in_time "stopping the stuck tests"
fi
set -e; stamp tests $t
limited "$CLONE_MAX" winvm pull "$NAME" C:/ci/junit.xml "$OUT/junit.xml" || true
in_time "pulling the results"

src=0; urc=0
if [ $SET = full ]; then
  t=$SECONDS; set +e
  limited "${WINVM_SMOKE_MAX:-3600}" winvm run "$NAME" "$HERE/smoke.ps1" > "$OUT/smoke.log" 2>&1; src=$?
  in_time "the smoke"
  [ $src -eq 0 ] || guard_stopped smoke
  set -e; stamp smoke $t
  
  t=$SECONDS; set +e
  limited "${WINVM_STANDARD_USER_MAX:-7200}" winvm run "$NAME" "$HERE/standard-user.ps1" "$COMMIT" \
    > "$OUT/standard-user.log" 2>&1; urc=$?
  in_time "the standard-user install"
  [ $urc -eq 0 ] || guard_stopped standard-user
  set -e; stamp standard-user $t
fi
stamp total $t0
if [ $SET = full ]; then echo "tests rc=$trc smoke rc=$src standard-user rc=$urc"
else echo "tests rc=$trc (short set; smoke and standard-user not run)"; fi | tee -a "$OUT/timings.txt"
[ $trc -eq 0 ] && [ $src -eq 0 ] && [ $urc -eq 0 ]
