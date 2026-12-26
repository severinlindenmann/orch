#!/bin/bash
# ORCH-4482: apply part 1 on a throwaway harness VM (as root in a harness VM, never on production):
#   echo <commit> > commit; scripts/fleet-vm/vm.sh debian-13 apply-test.sh fleet-apply.yaml.in commit
#
# Two workspaces from a fleet file (user, home 0700, linger, orch init, add-ons, model key from the store on stdin,
# budget and period, helpers only on that key); a second run changes nothing; one changed budget is one change;
# a workspace whose store item is missing fails alone (exit 1, listed) while the others stay done.
# ORCH-4567: apply installs the helper tool pinned in the file once for all users (no hand install), a second run
# leaves it, a new pinned version is one change.
# RESULT lines are the evidence (out/results.txt).
set -uo pipefail
cd /root/test
OUT=/root/test/out
mkdir -p "$OUT"
COMMIT=$(cat commit)
SERVERPY="/opt/orch/fleet/current/venv/bin/python -P -m orch_fleet"
ORCHBIN=/opt/orch/fleet/current/venv/bin/orch
R() { echo "RESULT $*" | tee -a "$OUT/results.txt"; }
say() { echo "== $(date -u +%H:%M:%S) $*"; }

BUDGET_A=${BUDGET_A:-20}
HELPER=${HELPER:-2.1.352}
helper() {  # the pinned helper tool (Claude Code's own builds; checksums from its release manifest)
  case $1 in
    2.1.352) x=8bc94a846d365351c589c3e249b3c15de0f4fa7b17e32b903ad137d9cfdfa2fa a=c8cb45c2b0d99c8ff8c8d5c82bee3164a367da500de74635afb656278edf8588 ;;
    2.1.353) x=6c8bbf41f69362e84ab62bfc261cd6d191de8c8c004fe4c4a93774e4c08df399 a=c0a351036fc325af165946ea617f801764388bfa24adf211f778fcbcefb5b75c ;;
  esac
  printf '  helper_tool:\n    version: %s\n    sha256: { x86_64: "%s", aarch64: "%s" }\n' "$1" "$x" "$a"
}
ws() {  # the workspaces block: ws a b [c]
  echo "workspaces:"
  for n in "$@"; do
    case $n in
      a) addons="[usage, services]" budget="{ usd: $BUDGET_A, period: month }" ;;
      b) addons="[usage]" budget="{ usd: 30, period: week }" ;;
      *) addons="[usage]" budget="{ usd: 5 }" ;;
    esac
    cat <<EOF
  - name: ws-$n
    user: ws-$n
    folder: /home/ws-$n/workspace
    code: W$(echo "$n" | tr a-z A-Z)
    group: team
    addons: $addons
    model: { source: api, item: key-ws-$n, budget: $budget }
EOF
  done
}
file() {
  local block
  if [ $# -eq 0 ]; then block="workspaces: []"; else block=$(ws "$@"); fi
  python3 - "$COMMIT" "$block" "$(helper "$HELPER")" > /etc/orch-fleet/fleet.yaml <<'PY'
import sys
t = open("/root/test/fleet-apply.yaml.in").read()
print(t.replace("@COMMIT@", sys.argv[1]).replace("@WORKSPACES@", sys.argv[2]).replace("@HELPER@", sys.argv[3]), end="")
PY
  chmod 600 /etc/orch-fleet/fleet.yaml
}
run_apply() {  # run_apply <label>: apply --json, keep its output, say exit, changed count, changed and failed steps
  $SERVERPY apply /etc/orch-fleet/fleet.yaml --json > "$OUT/apply-$1.json" 2> "$OUT/apply-$1.err"
  local rc=$?
  python3 - "$OUT/apply-$1.json" "$1" "$rc" <<'PY' | tee -a "$OUT/results.txt"
import json, sys
f, label, rc = sys.argv[1:]
try:
    d = json.load(open(f))
except ValueError:
    print(f"RESULT {label}: apply exit {rc}, no JSON (see apply-{label}.err)"); sys.exit()
print(f"RESULT {label}: apply exit {rc}; ok {d['ok']}; failed {d['failed']}; changed steps {d['changed']}")
for x in d["steps"]:
    if x["outcome"] in ("changed", "failed"):
        print(f"RESULT   {x['outcome']} {x.get('step', x.get('name'))}: {x.get('line', x.get('detail', ''))}")
PY
}
facts() {  # facts <label> <n...>: what is on the machine for each workspace, read as that user
  local label=$1; shift
  for n in "$@"; do
    u=ws-$n
    R "$label: $u uid $(id -u $u 2>/dev/null || echo none), home $(stat -c '%a %U' /home/$u 2>/dev/null), linger $(loginctl show-user $u -p Linger --value 2>/dev/null)"
    R "$label: $u workspace $(stat -c '%U' /home/$u/workspace/.orch 2>/dev/null || echo missing); add-ons on: $(runuser -u $u -- cat /home/$u/workspace/.orch/addons.json 2>/dev/null | python3 -c 'import json,sys; print(" ".join(sorted(json.load(sys.stdin).get("active", {}))))' 2>&1 | tail -1)"
    R "$label: $u usage $(runuser -u $u -- env -i HOME=/home/$u PATH=/usr/bin:/bin sh -c "cd /home/$u/workspace && $ORCHBIN usage list --json" 2>/dev/null | python3 -c '
import json, sys
d = json.load(sys.stdin)
for a in d.get("accounts", []):
    if a.get("removed"): continue
    lims = ["%s%s/%s" % (x.get("value"), x.get("unit"), x.get("period")) for x in a.get("rule", {}).get("limits", [])]
    print(a.get("label"), a.get("provider"), "key" if a.get("has_key", a.get("key")) else "", lims, end="; ")' 2>&1 | tail -1); only keys: $(runuser -u $u -- env -i HOME=/home/$u PATH=/usr/bin:/bin sh -c "cd /home/$u/workspace && $ORCHBIN usage only-keys --json" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("only_keys"))' 2>&1 | tail -1)"
  done
}

say "packages, the private address, the store"
export DEBIAN_FRONTEND=noninteractive
apt-get -q update >/dev/null && apt-get -q install -y git curl python3-yaml >/dev/null
# no hand-installed helper tool: fleet apply installs the pinned one (ORCH-4567)
R "setup: helper tool before apply: $(command -v claude || echo none)"
ip link add wt0 type dummy && ip addr add 100.90.0.10/24 dev wt0 && ip link set wt0 up
install -d -m 0700 /root/store /etc/orch-fleet
cat > /usr/local/bin/orch-store-test <<'EOF'
#!/bin/sh
# the test's store: get|put <name> in root's folder (exit 3 = missing)
set -eu
f=/root/store/$2
case $1 in
  get) [ -f "$f" ] || exit 3; cat "$f" ;;
  put) umask 077; cat > "$f" ;;
esac
EOF
chmod 0755 /usr/local/bin/orch-store-test
for n in a b; do
  printf 'sk-ant-api03-test%s%s' "$n" "$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')" > /root/store/key-ws-$n
done
chmod 600 /root/store/*
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1
R "setup: $(. /etc/os-release; echo $PRETTY_NAME), uv $(uv --version 2>&1)"

say "first boot as the template does it, with no workspaces yet"
file
work=$(mktemp -d /root/orch-fleet-boot.XXXXXX)
git init -q "$work/orch"
git -C "$work/orch" fetch -q --depth 1 https://github.com/severinlindenmann/orch "$COMMIT"
git -C "$work/orch" checkout -q FETCH_HEAD
PYTHONPATH="$work/orch/workspace-addons/fleet/src" python3 -P -m orch_fleet.bootstrap /etc/orch-fleet/fleet.yaml \
  > "$OUT/bootstrap.log" 2>&1
R "boot: bootstrap exit $?; last line: $(tail -1 "$OUT/bootstrap.log")"

say "1. two workspaces from the file"
file a b
run_apply first
facts first a b

tool() {  # tool <label>: where the helper tool points, its version as a workspace user, self-update off
  R "$1: helper tool $(readlink /usr/local/bin/claude || echo none); as ws-a: $(runuser -u ws-a -- env -i HOME=/home/ws-a PATH=/usr/local/bin:/usr/bin:/bin claude --version 2>&1 | head -1); versions kept: $(ls /opt/orch/fleet/helper-tool 2>/dev/null | tr '\n' ' '); self-update off: $(grep -c DISABLE_AUTOUPDATER /etc/claude-code/managed-settings.json 2>/dev/null)"
}
tool first

say "2. second run with the same file"
run_apply second

say "3. one changed budget"
BUDGET_A=25 file a b
run_apply budget
facts budget a
run_apply budget-again

say "4. a third workspace whose key is not in the store"
BUDGET_A=25 file a b c
run_apply missing-key
R "missing-key: ws-c user $(id -u ws-c >/dev/null 2>&1 && echo made || echo none)"
BUDGET_A=25 file a b
run_apply back-to-two

say "5. a new pinned helper tool version"
HELPER=2.1.353 BUDGET_A=25 file a b
run_apply helper-new
tool helper-new
HELPER=2.1.353 BUDGET_A=25 file a b
run_apply helper-new-again

say "6. no key value in any log, journal, command line or state file"
for n in a b; do
  v=$(cat /root/store/key-ws-$n)
  hits=$( { cat "$OUT"/*.json "$OUT"/*.err "$OUT"/*.log; journalctl --no-pager 2>/dev/null; cat /var/log/orch* 2>/dev/null;
            cat /var/lib/orch-fleet/*.json /var/lib/orch-fleet/*/* 2>/dev/null; cat /home/ws-*/workspace/.orch/logs/* 2>/dev/null; } | grep -c -F "$v")
  R "secrets: key-ws-$n value found in logs and state: $hits"
done
R "done"
