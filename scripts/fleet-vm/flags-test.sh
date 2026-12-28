#!/bin/bash
# ORCH-4543: orch server setup with flags only, on a throwaway harness VM (as root in a harness VM, never on production):
#   echo <pushed commit> > commit; scripts/fleet-vm/vm.sh debian-13 scripts/fleet-vm/flags-test.sh commit
#
# orch comes from GitHub's source download, as a normal install does (no git: the commit is written into it by GitHub).
# A missing list stops the setup before anything changes; a list that differs from the release stops it before that
# program is installed; then relay and publish come up behind Caddy with the firewall on, a second run changes nothing.
# RESULT lines are the evidence (out/results.txt).
set -uo pipefail
cd /root/test
OUT=/root/test/out
COMMIT=$(cat commit)
UV=0.14.0
R() { echo "RESULT $*" | tee -a "$OUT/results.txt"; }
fail() { R "FAIL: $*"; journalctl -u orch-relay -u orch-publish -u caddy -u kiri --no-pager -n 60 > "$OUT/journal.txt" 2>&1; exit 1; }
want() { [ "$2" = "$3" ] && R "ok: $1: $2" || fail "$1: got $2, not $3"; }
export DEBIAN_FRONTEND=noninteractive PATH=/root/.local/bin:$PATH

apt-get -q update >/dev/null && apt-get -q install -y git curl python3 wireguard-tools >/dev/null || fail "packages"
arch=$(uname -m)
curl -fsSL "https://github.com/astral-sh/uv/releases/download/$UV/uv-$arch-unknown-linux-gnu.tar.gz" | tar -xz -C /tmp || fail "uv"
install -m 0755 "/tmp/uv-$arch-unknown-linux-gnu/uv" /usr/local/bin/uv
zip=https://github.com/severinlindenmann/orch/archive/$COMMIT.zip
uv tool install -q "orch-workspace @ $zip#subdirectory=workspace" \
  --with "orch-fleet @ $zip#subdirectory=workspace-addons/fleet" || fail "orch install"
LIST=$(find /root/.local/share/uv/tools -name releases.json -path '*orch_fleet*')
want "commit in GitHub's source download" "$(cat "$(dirname "$LIST")/commit.txt")" "$COMMIT"

# a private network interface: a WireGuard one without peers
ip link add wt0 type wireguard && wg set wt0 private-key <(wg genkey) listen-port 51820 \
  && ip addr add 10.99.0.2/24 dev wt0 && ip link set wt0 up || fail "wt0"

FLAGS=(--role relay --relay-host relay.fleettest.example --role publish --publish-host publish.fleettest.example
       --private-if wt0 --keep-public-ssh)
setup() {  # setup <run name> <more flags>: RC, SECS and LOG
  local start; start=$(date +%s); LOG=$OUT/$1.log; shift
  (cd /root && orch server setup "${FLAGS[@]}" "$@") > "$LOG" 2>&1; RC=$?
  cat "$LOG"; SECS=$(( $(date +%s) - start ))
}

mv "$LIST" /root/list.json
setup no-list
want "no list: exit" "$RC" 2
R "no list says: $(tail -1 "$LOG")"
[ ! -e /opt/orch ] && [ ! -e /var/lib/orch-fleet ] || fail "a run without a list changed the server"

python3 - "$LIST" <<'PY'
import json, sys
d = json.load(open("/root/list.json"))
d["relay"]["sha256"] = {a: "0" * 64 for a in d["relay"]["sha256"]}
json.dump(d, open(sys.argv[1], "w"))
PY
setup wrong-list
want "wrong relay checksum: exit" "$RC" 2
R "wrong checksum says: $(grep Refused "$LOG")"
[ ! -e /opt/orch/bin/orch-relay ] || fail "a relay with a wrong checksum was installed"

mv /root/list.json "$LIST"
setup first
want "first run: exit" "$RC" 0
R "first run: $SECS s, $(tail -1 "$LOG")"
(cd /root && orch server confirm) | tee "$OUT/confirm.log"
for h in relay:8103 publish:8102; do
  want "${h%:*} answers" "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:${h#*:}/health")" 200
  want "${h%:*} behind Caddy" "$(curl -s -o /dev/null -w '%{http_code}' -H "Host: ${h%:*}.fleettest.example" http://127.0.0.1/health)" 308
done
for p in relay publish; do
  want "$p program" "$(sha256sum "/opt/orch/bin/orch-$p" | cut -d' ' -f1)" \
    "$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[sys.argv[2]]["sha256"][sys.argv[3]])' "$LIST" "$p" "$arch")"
done
want "firewall" "$(ufw status | head -1)" "Status: active"

setup second
want "second run: exit" "$RC" 0
want "second run" "$(tail -1 "$LOG")" "Nothing to change."
(cd /root && orch server check) > "$OUT/check.log" 2>&1; want "server check without a file: exit" "$?" 0
systemctl start orch-fleet-check.service; want "daily check: exit" "$?" 0
R "status: $(cd /root && orch server status)"

FLAGS=(--role relay --relay-host relay.fleettest.example --private-if wt0)
setup role-left-out
want "a role left out: exit" "$RC" 2
R "a role left out says: $(tail -1 "$LOG")"
R "done"
