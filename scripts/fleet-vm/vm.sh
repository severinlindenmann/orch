#!/bin/bash
# Throwaway test VM for the fleet add-on (ORCH-4478): make a fresh Ubuntu 24.04 or Debian 13 VM with incus,
# reach it by ssh, run one test script in it as root, copy back its out/ folder, remove the VM.
#
#   scripts/fleet-vm/vm.sh <ubuntu-24.04|debian-13> <test-script> [files to copy in...]
#
# Runs on the test machine orch-edge (never on a production server). One VM at a time: a second run waits for
# the lock. Environment: FLEET_VM_KEEP=1 keeps the VM for a look afterwards (removed by the next run),
# FLEET_VM_MEMORY (default 2GiB), FLEET_VM_DISK (default 10GiB). Exit code = the test script's exit code.
set -euo pipefail

usage() { echo "Usage: $0 <ubuntu-24.04|debian-13> <test-script> [files...]" >&2; exit 2; }
[ $# -ge 2 ] || usage
case "$1" in
  ubuntu-24.04) IMAGE=images:ubuntu/24.04/cloud ;;
  debian-13) IMAGE=images:debian/13/cloud ;;
  *) usage ;;
esac
SYSTEM=$1; SCRIPT=$2; shift 2
[ -f "$SCRIPT" ] || { echo "No test script at $SCRIPT." >&2; exit 2; }
command -v incus >/dev/null || { echo "incus is not installed on this machine (see ORCH-4478)." >&2; exit 2; }

NAME=fleet-test-${SYSTEM//./}  # incus names: letters, digits and hyphens only
STATE=${XDG_STATE_HOME:-$HOME/.local/state}/fleet-vm
mkdir -p "$STATE"
exec 9>"$STATE/lock"
flock 9  # one VM at a time on this machine

KEY=$STATE/id_ed25519
[ -f "$KEY" ] || ssh-keygen -q -t ed25519 -N '' -C fleet-vm -f "$KEY"
OUT=$STATE/out-$SYSTEM-$(date -u +%Y%m%dT%H%M%SZ)
mkdir -p "$OUT"

remove() { incus delete --force "$NAME" >/dev/null 2>&1 || true; }
remove  # a VM a kept or stopped run left behind
if [ "${FLEET_VM_KEEP:-0}" != 1 ]; then trap remove EXIT; fi

USERDATA=$(cat <<EOF
#cloud-config
users:
  - name: root
    ssh_authorized_keys: ["$(cat "$KEY.pub")"]
disable_root: false
ssh_pwauth: false
package_update: false
EOF
)
echo "Making $NAME from $IMAGE ..."
incus launch "$IMAGE" "$NAME" --vm \
  -c limits.memory="${FLEET_VM_MEMORY:-2GiB}" -c limits.cpu=2 -c security.secureboot=false \
  -d root,size="${FLEET_VM_DISK:-10GiB}" \
  -c cloud-init.user-data="$USERDATA" >/dev/null

ip=""
for _ in $(seq 1 300); do  # the agent and an address come up after boot (nested arm64 on orch-edge: 3-8 min)
  ip=$(incus list "$NAME" -c 4 -f csv 2>/dev/null | grep -oE '^[0-9.]+' | head -1 || true)
  [ -n "$ip" ] && incus exec "$NAME" -- cloud-init status --wait >/dev/null 2>&1 && break
  sleep 3
done
[ -n "$ip" ] || { echo "The VM got no address within 15 minutes." >&2; exit 1; }
# The VM's host key comes through incus itself (not over the network), so ssh checks it like any other host
KNOWN=$STATE/known_hosts-$SYSTEM
incus exec "$NAME" -- cat /etc/ssh/ssh_host_ed25519_key.pub | awk -v ip="$ip" '{print ip, $1, $2}' > "$KNOWN"
OPTS=(-i "$KEY" -o StrictHostKeyChecking=yes -o UserKnownHostsFile="$KNOWN" -o LogLevel=ERROR -o ConnectTimeout=10)
SSH=(ssh "${OPTS[@]}" "root@$ip")
for _ in $(seq 1 30); do "${SSH[@]}" true 2>/dev/null && break; sleep 2; done
"${SSH[@]}" true || { echo "The VM at $ip does not answer on ssh." >&2; exit 1; }
echo "VM $NAME at $ip answers on ssh."

"${SSH[@]}" 'mkdir -p /root/test/out'
scp -q "${OPTS[@]}" "$SCRIPT" "$@" "root@$ip:/root/test/"
set +e
"${SSH[@]}" "cd /root/test && bash ./$(basename "$SCRIPT")" 2>&1 | tee "$OUT/run.log"
rc=${PIPESTATUS[0]}
set -e
scp -q -r "${OPTS[@]}" "root@$ip:/root/test/out" "$OUT/" 2>/dev/null || true
echo "Test script exit $rc; output in $OUT"
exit "$rc"
